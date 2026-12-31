# The earlier dlib engine

Kept for reference and comparison. The station uses SCRFD and ArcFace (`src/face_model.py`)
and imports nothing from this folder.

| | dlib (here) | Now |
| --- | --- | --- |
| Finds faces | HOG detector | SCRFD |
| Describes a face | 128 numbers, dlib ResNet | 512 numbers, ArcFace |
| Match limit used | 0.08 cosine distance | 0.55 cosine distance |

The two kinds of face data cannot be mixed. To try it separately, install `requirements.txt` in
its own virtual environment; dlib may need CMake and a compiler.
