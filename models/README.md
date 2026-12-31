# Face models

`python scripts/get_models.py` puts two files here. They are not stored in Git.

| File | Job |
| --- | --- |
| `det_500m.onnx` | SCRFD: finds faces and the eyes, nose and mouth corners |
| `w600k_mbf.onnx` | ArcFace (MobileFaceNet): turns a face into 512 numbers |

Source: InsightFace `buffalo_sc`, release v0.7. **InsightFace offers its models for
non-commercial research only.** Ask recognition-oss-pack@insightface.ai about any other use.
