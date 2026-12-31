"""Face recognition station."""
import os

# Refuse absurdly large images before they fill the memory. OpenCV reads this when first imported.
os.environ.setdefault("OPENCV_IO_MAX_IMAGE_PIXELS", str(40_000_000))
