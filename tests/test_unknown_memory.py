import csv
import io
from pathlib import Path
import tempfile
import time
import unittest
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import patch
import numpy as np

from src import config
from src.database import DatabaseManager
from src.recognition_engine import RecognitionEngine, RecognizedFace, FaceBox
from src.unknowns import UnknownStore, vector
from src.unknown_tracking import UnknownMemory, crop_observation


def embedding(index=0, offset=0):
    v = np.zeros(128)
    v[index] = 1
    v[127] = offset
    return vector(v)


def samples(index=0, quality=.8):
    rng = np.random.default_rng(4)
    return [dict(encoding=embedding(index, i*.01), quality=quality,
                 crop=rng.integers(40,200,(120,120,3),dtype=np.uint8)) for i in range(3)]


class UnknownMemoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = DatabaseManager(str(Path(self.temp.name)/'faces.db'))
        self.addCleanup(self.db.close)
        self.store = UnknownStore(self.db)

    def test_many_frames_reentry_restart_and_csv(self):
        person = self.store.resolve(samples(), 'encounter1')
        for _ in range(100):
            self.assertEqual(self.store.resolve(samples(), 'encounter1'), person)
        reopened = UnknownStore(self.db)
        self.assertEqual(reopened.resolve(samples(), 'encounter2'), person)
        rows = reopened.list_people()['people']
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]['sessions'],2)
        records = list(csv.DictReader(io.StringIO(reopened.export_csv())))
        self.assertEqual(len(records),1)
        self.assertEqual(records[0]['Unknown ID'], 'Unknown0001')

    def test_two_people_and_cooccurring_exclusion(self):
        a = self.store.resolve(samples(0), 'a')
        b = self.store.resolve(samples(1), 'b', excluded={a})
        self.assertNotEqual(a,b)
        self.assertIsNone(self.store.resolve(samples(0), 'b', excluded={a}))

    def test_ambiguous_observation_never_merges(self):
        a=self.store.resolve(samples(0), 'a')
        b=self.store.resolve(samples(1), 'b')
        with self.db.pool.get_connection() as conn:
            conn.execute('UPDATE unknown_people SET template=?,anchor=? WHERE id=?', (embedding(0,.01).tobytes(),embedding(0,.01).tobytes(),b))
        self.assertIsNone(self.store.resolve(samples(0), 'uncertain'))
        self.assertEqual(len(self.store.list_people()['people']),2)

    def test_quality_cap_duplicates_and_weighted_template(self):
        person=self.store.resolve(samples(0,.7), 'a')
        self.store.resolve(samples(0,.95), 'a')
        with self.db.pool.get_connection() as conn:
            rows=conn.execute('SELECT * FROM unknown_samples').fetchall()
            self.assertLessEqual(len(rows),config.UNKNOWN_MAX_SAMPLES)
            self.assertGreaterEqual(max(r['quality'] for r in rows),.95)
        bad=samples(); bad[0]['quality']=.1
        with self.assertRaises(ValueError): self.store.resolve(bad,'bad')
        self.assertEqual(len(self.store.list_people()['people']),1)

    def test_manual_naming_enrolls_and_preserves_unknown_id(self):
        person=self.store.resolve(samples(), 'a')
        identity=self.store.identify(person, 'Popy')
        engine=RecognitionEngine(self.db)
        self.assertEqual(engine.match_embedding(embedding())[:2], (True,'Popy'))
        row=self.store.list_people()['people'][0]
        self.assertEqual(row['unknown_id'],'Unknown0001')
        self.assertEqual(row['assigned_name'],'Popy')
        self.assertEqual(row['identity_id'],identity)
        self.assertEqual(row['status'],'Identified')
        self.assertEqual(len(row['naming_history']),1)
        self.assertIn('Popy',self.store.export_csv())

    def test_name_correction_keeps_enrollment_and_history(self):
        person=self.store.resolve(samples(),'a')
        identity=self.store.identify(person,'Popy')
        self.assertEqual(self.store.identify(person,'Poppy',rename=True),identity)
        self.assertEqual(self.db.get_identity_count(),1)
        self.assertEqual(self.db.get_identity_by_id(identity)['name'],'Poppy')
        row=self.store.list_people()['people'][0]
        self.assertEqual([e['assigned_name'] for e in row['naming_history']],['Popy','Poppy'])

    def test_closed_database_restart_preserves_match(self):
        person=self.store.resolve(samples(),'before-restart')
        self.db.close()
        db=DatabaseManager(str(Path(self.temp.name)/'faces.db'))
        self.addCleanup(db.close)
        reopened=UnknownStore(db)
        self.assertEqual(reopened.resolve(samples(),'after-restart'),person)

    def test_native_calls_are_serialized_across_detection_and_attention(self):
        import src.recognition_engine as module
        counter=threading.Lock()
        active=0
        peak=0
        def call(result):
            def probe(*args,**kwargs):
                nonlocal active,peak
                with counter:
                    active+=1
                    peak=max(peak,active)
                time.sleep(.005)
                with counter: active-=1
                return result
            return probe
        engine=RecognitionEngine(self.db)
        if hasattr(engine,'detector'): engine.detector.session=None
        fake=SimpleNamespace(face_locations=call([(0,120,120,0)]),
            face_encodings=call([embedding()]), face_landmarks=call([]))
        with patch.object(module,'HAS_FACE_RECOGNITION',True), patch.object(module,'face_recognition',fake):
            with ThreadPoolExecutor(4) as pool:
                futures=[]
                for i in range(8):
                    futures.append(pool.submit(engine.detect_and_extract,np.zeros((120,120,3),np.uint8)))
                    futures.append(pool.submit(engine.check_attention,np.zeros((120,120,3),np.uint8),FaceBox(0,120,120,0)))
                for f in futures: f.result()
        self.assertEqual(peak,1)

    def test_live_labels_keep_persistent_unknown_id(self):
        from src import app as web
        face=RecognizedFace(FaceBox(0,120,120,0),embedding(),'Unknown0123',0,2,False,unknown_id='Unknown0123')
        engine=SimpleNamespace(overlay=SimpleNamespace(get_active_faces=lambda:[face]))
        with patch.object(web,'recognition_engine',engine), patch.object(web,'initialize_pipeline'):
            response=web.app.test_client().get('/api/recognition/live')
        self.assertEqual(response.json['faces'][0]['name'],'Unknown0123')
        self.assertFalse(response.json['faces'][0]['recognized'])

    def test_existing_profile_requires_explicit_link(self):
        identity=self.db.add_identity('Rahul',embedding(1).tobytes())
        person=self.store.resolve(samples(), 'a')
        before=self.db.get_identity_by_id(identity)['encoding']
        with self.assertRaises(FileExistsError): self.store.identify(person,'Rahul')
        self.assertIsNone(self.store.list_people()['people'][0]['assigned_name'])
        self.assertEqual(self.store.identify(person,identity_id=identity),identity)
        self.assertEqual(self.db.get_identity_count(),1)
        self.assertEqual(self.db.get_identity_by_id(identity)['encoding'],before)

    def test_expiry_deletes_biometrics_preserves_confirmed_enrollment(self):
        now=time.time()
        person=self.store.resolve(samples(),'a',now=now)
        identity=self.store.identify(person,'Popy')
        self.store.expire(now=now+7*86400+1)
        self.assertEqual(self.store.list_people()['people'][0]['samples'],[])
        self.assertIsNotNone(self.db.get_identity_by_id(identity))
        self.assertIn('Popy',self.store.export_csv())
        with self.db.pool.get_connection() as conn:
            self.assertIsNone(conn.execute('SELECT template FROM unknown_people').fetchone()[0])
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM unknown_samples').fetchone()[0],0)
        with self.assertRaises(ValueError): self.store.identify(person,'Fresh name')

    def test_delete_and_csv_failure_recovery(self):
        person=self.store.resolve(samples(),'a')
        with patch('src.unknowns.os.replace', side_effect=OSError('disk unavailable')):
            self.store.identify(person,'Popy')
        self.assertIn('CSV',self.store.error)
        self.assertEqual(self.db.get_identity_count(),1)
        self.store.export_csv()
        self.assertIsNone(self.store.error)
        self.store.expire(person_id=person)
        self.assertEqual(self.store.list_people()['people'][0]['status'],'Deleted')
        self.assertIsNone(self.store.resolve(samples(),'a',person_id=person))

    def test_tracker_async_repeated_frames_and_multiple_faces(self):
        self.db._unknown_store=self.store
        memory=UnknownMemory(self.db)
        memory.start()
        self.addCleanup(memory.stop)
        frame=np.random.default_rng(7).integers(50,190,(160,320,3),dtype=np.uint8)
        def faces():
            return [RecognizedFace(FaceBox(0,140,140,0),embedding(), 'Unknown',0,2,False),
                    RecognizedFace(FaceBox(0,300,140,160),embedding(1),'Unknown',0,2,False)]
        for now in [0,.5,1]:
            memory.observe(frame,faces(),now=now)
        memory.queue.join()
        result=faces()
        memory.observe(frame,result,now=1.5)
        self.assertEqual(len({f.unknown_id for f in result}),2)
        self.assertTrue(all(f.unknown_id and not f.is_match and f.identity_id is None for f in result))
        self.assertEqual(len(self.store.list_people()['people']),2)
        self.assertIsNone(memory.error)

    def test_available_landmarks_align_crop_and_gate_confidence(self):
        frame=np.random.default_rng(7).integers(50,190,(140,140,3),dtype=np.uint8)
        points=np.array([[38,52],[74,52],[56,72],[42,92],[71,92]],dtype=np.float32)
        face=RecognizedFace(FaceBox(0,140,140,0),embedding(),'Unknown',0,2,False,
                            landmarks=points,detection_confidence=.95)
        sample=crop_observation(frame,face)
        self.assertEqual(sample['crop'].shape,(112,112,3))
        np.testing.assert_allclose(sample['encoding'],embedding())
        face.detection_confidence=.1
        self.assertIsNone(crop_observation(frame,face))

    def test_slow_storage_has_bounded_queue_and_does_not_block_observation(self):
        self.db._unknown_store=self.store
        memory=UnknownMemory(self.db)
        entered,release=threading.Event(),threading.Event()
        original=self.store.resolve
        def blocked(*args,**kwargs):
            entered.set()
            if not release.wait(3): raise RuntimeError('Test writer was not released')
            return original(*args,**kwargs)
        frame=np.random.default_rng(7).integers(50,190,(140,140,3),dtype=np.uint8)
        def observe(now):
            face=RecognizedFace(FaceBox(0,140,140,0),embedding(),'Unknown',0,2,False)
            memory.observe(frame,[face],now=now)
        with patch.object(self.store,'resolve',side_effect=blocked):
            memory.start()
            try:
                for now in [0,.5,1]: observe(now)
                self.assertTrue(entered.wait(2))
                for now in range(6,50): observe(now)
                self.assertLessEqual(memory.queue.qsize(),2)
                self.assertGreater(memory.dropped,0)
            finally:
                release.set()
                memory.stop()
        self.assertIsNone(memory.error)

    def test_api_archive_is_private_and_camera_independent(self):
        from src import app as web
        person=self.store.resolve(samples(),'a')
        self.db._unknown_store=self.store
        with patch.object(web,'db_manager',self.db), patch.object(web,'recognition_engine',None), \
             patch.object(config,'ADMIN_ENROLLMENT_TOKEN','123456789'), \
             patch.object(web,'initialize_pipeline',side_effect=AssertionError('Camera must not start')):
            client=web.app.test_client()
            headers={'Authorization':'Bearer 123456789'}
            image_id=self.store.list_people()['people'][0]['samples'][0]
            urls=['/api/unknowns',f'/api/unknowns/{person}/images/{image_id}','/api/unknowns/history.csv']
            for url in urls:
                self.assertEqual(client.get(url).status_code,401)
                response=client.get(url,headers=headers)
                self.assertEqual(response.status_code,200)
                self.assertEqual(response.headers['Cache-Control'],'no-store')
            self.assertEqual(client.post(f'/api/unknowns/{person}/identify',json={'name':'Popy'}).status_code,401)
            self.assertEqual(client.post(f'/api/unknowns/{person}/identify',json={'name':'Popy'},headers=headers).status_code,200)
            self.assertEqual(client.get('/api/unknowns?offset=no',headers=headers).status_code,400)
            self.assertEqual(client.delete(f'/api/unknowns/{person}',headers=headers).status_code,200)
            self.assertEqual(client.get(urls[1],headers=headers).status_code,404)


if __name__=='__main__':
    unittest.main()
