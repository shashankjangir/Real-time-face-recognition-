"""
Flask Web Dashboard & API Server for Real-Time Facial Recognition & Access System
Provides live MJPEG annotated video streaming, REST APIs, dynamic CSV reporting,
and real-time telemetry analytics.
"""

import uuid
import logging
import logging.handlers
import signal
import threading
import time
from datetime import datetime, timedelta
from flask import Flask, g, redirect, render_template, Response, request, jsonify, url_for

from . import auth, config, housekeeping, phones
from .access import DecisionCoordinator
from .database import get_db_manager, close_db_manager, DatabaseManager
from .camera import CameraManager, SyntheticBackend
from .recognition_engine import RecognitionEngine, FrameQueue, RecognitionWorker
from .utils import ReportGenerator

logger = logging.getLogger(__name__)

# Initialize Flask App
app = Flask(__name__)
app.config['JSON_SORT_KEYS'] = False
app.config['MAX_CONTENT_LENGTH'] = config.MAX_UPLOAD_BYTES

# Global Pipeline State
db_manager: DatabaseManager = None
camera_manager: CameraManager = None
recognition_engine: RecognitionEngine = None
frame_queue: FrameQueue = None
workers = []
session_id = str(uuid.uuid4())
pipeline_initialized = False


pipeline_lock = threading.Lock()
runtime = None
coordinator = None  # Outlives the camera, so PIN and staff approval keep working without it
coordinator_lock = threading.Lock()
camera_off = False  # Turned off by staff; starting the station turns it on again
camera_retry_at = 0.0
stopping = False  # Set once the server is closing, so a late request cannot reopen the camera


@app.errorhandler(RuntimeError)
def unavailable(exc):
    return jsonify({'status': 'unhealthy', 'message': str(exc)}), 503


@app.errorhandler(413)
def too_large(exc):
    return jsonify({'status': 'error', 'message': f'The file is larger than {config.MAX_UPLOAD_BYTES // 2**20} MB.'}), 413


def get_coordinator():
    global coordinator
    with coordinator_lock:
        db = get_db_manager()
        if coordinator is None or coordinator.db is not db:
            coordinator = DecisionCoordinator(db, app.config.get('ACCESS_ACTION'))
        return coordinator


def camera_ready():
    """Whether faces can be recognised right now."""
    global camera_retry_at
    try:
        if pipeline_initialized:
            runtime.check_health()
            return True
        # Opening a missing camera can take seconds, so the door screen must not wait for it each time.
        if time.monotonic() < camera_retry_at or pipeline_lock.locked():
            return False
        camera_retry_at = time.monotonic() + config.CAMERA_RETRY_MAX_SECONDS
        initialize_pipeline()
        return True
    except RuntimeError:
        return False


def switch_camera(on):
    """Turn the camera on or off. Off releases it, so other programs can use it."""
    global camera_off, camera_retry_at
    camera_off = not on
    if on:
        camera_retry_at = 0.0
        get_coordinator().failure = None  # Everything that could have failed starts afresh.
        initialize_pipeline()
    else:
        shutdown_pipeline()


def initialize_pipeline():
    global db_manager, camera_manager, recognition_engine, frame_queue
    global workers, pipeline_initialized, runtime, session_id
    with pipeline_lock:
        if stopping:
            raise RuntimeError('The station is shutting down.')
        if camera_off:
            raise RuntimeError('The camera is turned off.')
        if pipeline_initialized:
            runtime.check_health()
            return
        from .runtime import RecognitionRuntime
        RecognitionEngine.ensure_model_available()
        db_manager = get_db_manager()
        recognition_engine = RecognitionEngine(db_manager=db_manager)
        if db_manager.people.old_faces():
            from .enroll import convert_old_faces
            converted, missing = convert_old_faces(db_manager, recognition_engine)
            logger.warning('New face model: %d people converted from their photo, %d must be captured again (People, "No face yet").',
                           converted, len(missing))
            recognition_engine.reload_identities()
        camera_manager = CameraManager()
        session_id = str(uuid.uuid4())
        runtime = RecognitionRuntime(recognition_engine, camera_manager, session_id,
                                     coordinator=get_coordinator())
        try:
            runtime.start()
        except Exception:
            runtime.stop()
            raise
        frame_queue, workers = runtime.queue, runtime.workers
        pipeline_initialized = True


def shutdown_pipeline():
    global pipeline_initialized
    with pipeline_lock:
        pipeline_initialized = False
        if runtime:
            runtime.stop()


def configure_logging():
    """Log to the console and a size-limited file; returns the handlers to remove on exit."""
    formatter = logging.Formatter('%(asctime)s %(levelname)s %(name)s: %(message)s')
    handlers = [logging.StreamHandler(),
                logging.handlers.RotatingFileHandler(config.LOG_FILE, maxBytes=config.LOG_MAX_BYTES,
                                                     backupCount=config.LOG_BACKUP_COUNT, encoding='utf-8')]
    root = logging.getLogger()
    root.setLevel(config.LOG_LEVEL)
    for handler in handlers:
        handler.setFormatter(formatter)
        root.addHandler(handler)
    # Request lines repeat several times a second and can contain names.
    logging.getLogger('werkzeug').setLevel(logging.WARNING)
    return handlers


def run_server(phone_hosts=()):
    """Run the dashboard until interrupted, then close the camera, session and database.

    phone_hosts: this computer's network addresses, to also open the encrypted address for phones.
    """
    global stopping, camera_retry_at, camera_off
    camera_retry_at, camera_off = 0.0, False
    tls = (config.TLS_CERTIFICATE, config.TLS_KEY) if config.TLS_CERTIFICATE and config.TLS_KEY else None
    if tls is None and config.WEB_HOST not in ('127.0.0.1', 'localhost', '::1'):
        raise SystemExit('Opening the station to the network needs HTTPS, because passwords are sent. '
                         'Set TLS_CERTIFICATE and TLS_KEY, or leave WEB_HOST unset. See docs/accounts.md.')
    handlers = configure_logging()

    def interrupt(signum, frame):
        raise KeyboardInterrupt

    # Service managers stop programs with SIGTERM; treat it like Ctrl+C.
    previous, jobs = signal.signal(signal.SIGTERM, interrupt), None
    phone_server = None
    try:
        interrupted = get_db_manager().mark_interrupted_sessions()
        if interrupted:
            logger.warning("%d earlier session(s) ended without a clean shutdown.", interrupted)
        if not get_db_manager().accounts.exist():
            logger.warning("No admin account yet. Create one with: python accounts.py add NAME --role admin")
        jobs = housekeeping.start(get_db_manager())
        if not camera_ready():
            logger.warning("Faces cannot be recognised yet. PIN and staff approval work; the camera is tried again.")
        logger.info("Dashboard: %s://%s:%s | Database: %s", 'https' if tls else 'http', config.WEB_HOST, config.WEB_PORT, config.DATABASE_FILE)
        if phone_hosts:
            phone_server = phones.PhoneServer(app, phone_hosts).start()
            logger.info("Phones: https://%s:%s", phone_hosts[0], phone_server.port)
        app.run(host=config.WEB_HOST, port=config.WEB_PORT, debug=config.DEBUG_MODE,
                threaded=config.THREADED_MODE, use_reloader=False, ssl_context=phones.secure_context(*tls) if tls else None)
    except KeyboardInterrupt:
        pass
    finally:
        stopping = True
        logger.info("Shutting down.")
        if phone_server:
            phone_server.stop()
        if jobs:
            jobs[0].set()
            jobs[1].join(timeout=30)
        try:
            shutdown_pipeline()
        finally:
            close_db_manager()
            signal.signal(signal.SIGTERM, previous)
            for handler in handlers:
                logging.getLogger().removeHandler(handler)
                handler.close()


def bounded_argument(name, default, maximum, minimum=1):
    """Read a whole number from minimum to maximum, or raise ValueError."""
    raw = request.args.get(name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError:
        value = minimum - 1
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} must be a whole number from {minimum} to {maximum}.")
    return value


def bad_request(exc):
    return jsonify({'status': 'error', 'message': str(exc)}), 400


@app.route('/')
def index():
    return redirect(url_for('door.staff_page'))


@app.route('/history')
def history():
    return render_template('history.html')


@app.route('/stream.mjpg')
def video_stream():
    """MJPEG stream serving live frames with visual annotation overlays."""
    initialize_pipeline()

    return Response(runtime.stream(), mimetype='multipart/x-mixed-replace; boundary=frame')


@app.route('/api/stats')
def api_stats():
    """Return JSON telemetry metrics."""
    initialize_pipeline()
    stats = db_manager.get_statistics(hours=24)
    telemetry = runtime.snapshot()
    latency = telemetry["delivery_to_decision_latency"]

    return jsonify({
        'status': 'success',
        'identities_enrolled': stats.get('total_enrolled', len(recognition_engine.known_names)),
        'classification_accuracy': None,
        'camera': {'backend': type(camera_manager.backend).__name__,
                   'autofocus': bool(getattr(camera_manager.backend, 'autofocus_enabled', False)),
                   'resolution': [config.CAMERA_WIDTH, config.CAMERA_HEIGHT]},
        'fps': telemetry['capture_fps'],
        'telemetry': telemetry,
        'avg_latency_ms': round(latency['mean_ms'], 1) if latency else None,
        'total_recognitions_24h': stats.get('total_recognitions', 0),
        'unique_identities_24h': stats.get('unique_identities', 0),
        'workers_active': sum(w.is_alive() for w in workers),
        'session_id': session_id
    })


@app.route('/api/logs')
def api_logs():
    """Query recent access logs using indexed timestamp search."""
    try:
        limit = bounded_argument('limit', 50, config.MAX_HISTORY_ROWS)
        hours = bounded_argument('hours', 24, config.MAX_HISTORY_HOURS)
        offset = bounded_argument('offset', 0, 1_000_000, minimum=0)
        decision = request.args.get('decision') or None
        if decision not in (None, 'allow', 'deny'):
            raise ValueError('decision must be allow or deny.')
    except ValueError as exc:
        return bad_request(exc)
    # History stays readable while the camera is lost.
    logs = get_db_manager().get_recent_logs(limit=limit, name=request.args.get('name'), hours=hours, offset=offset,
                                            decision=decision, search=request.args.get('q', '')[:120])
    return jsonify({
        'status': 'success',
        'count': len(logs),
        'logs': logs
    })


@app.route('/api/csv')
def api_csv():
    """Generate dynamic CSV transaction report and download file."""
    try:
        hours = bounded_argument('hours', 168, config.MAX_HISTORY_HOURS)
    except ValueError as exc:
        return bad_request(exc)
    name = request.args.get('name', default=None, type=str)

    start_date = (datetime.now() - timedelta(hours=hours)).isoformat()
    end_date = datetime.now().isoformat()

    auth.record('exported access history', name, f'{hours} hours')
    content = ReportGenerator(get_db_manager()).generate_access_log_csv(
        start_date=start_date,
        end_date=end_date,
        person_name=name
    )

    return Response(
        content,
        mimetype="text/csv",
        headers={"Content-Disposition": f"attachment; filename=access_audit_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"}
    )


@app.route('/api/enrollment/quality', methods=['POST'])
def enrollment_quality():
    initialize_pipeline()
    get_coordinator().enrolling()
    from .enroll import face_quality_report
    if isinstance(camera_manager.backend, SyntheticBackend):
        return jsonify(status='error', message='Quality checks require a real camera.'), 503
    frame = camera_manager.get_frame()
    if frame is None:
        return jsonify(status='error', message='No camera frame is available.'), 503
    detections = recognition_engine.detect_and_extract(frame)
    if len(detections) != 1:
        return jsonify(status='success', face_count=len(detections), ready=False,
                       score=None, threshold=config.ENROLLMENT_MIN_QUALITY, components={},
                       guidance=['No face detected. Face the camera and check the lighting.' if not detections
                                 else 'More than one face detected. Only one person should be in view.'])
    box, _ = detections[0]
    return jsonify(status='success', face_count=1, **face_quality_report(frame, box))


@app.route('/health')
def health():
    """Healthcheck endpoint."""
    initialize_pipeline()
    if g.user is None:
        return jsonify({'status': 'healthy'})
    return jsonify({
        'status': 'healthy',
        'timestamp': datetime.now().isoformat(),
        'hardware_target': 'Raspberry Pi 5',
        'fps_throughput': runtime.snapshot()['capture_fps'],
        'identities_loaded': len(recognition_engine.known_names),
        'workers_running': sum(w.is_alive() for w in workers),
        'database_status': 'connected'
    })


def create_app():
    initialize_pipeline()
    return app


# Imported last: these modules use the pipeline state defined above.
from .routes.accounts import routes as account_routes  # noqa: E402
from .routes.people import routes as people_routes  # noqa: E402
from .routes.door import routes as door_routes  # noqa: E402
from .routes.mess import routes as mess_routes  # noqa: E402
from .routes.coupons import routes as coupon_routes  # noqa: E402

auth.install(app, lambda: get_db_manager())
app.register_blueprint(account_routes)
app.register_blueprint(people_routes)
app.register_blueprint(door_routes)
app.register_blueprint(mess_routes)
app.register_blueprint(coupon_routes)
