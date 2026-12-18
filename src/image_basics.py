
import cv2
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
image_path = BASE_DIR / "data" / "raw" / "sample_bill.png"

# Read the image
image = cv2.imread(str(image_path))

# Check whether image was loaded
if image is None:
    print("Image not found!")
    
else:
    print("Image loaded successfully")

    # Display image dimensions
    print("Image shape:", image.shape)

    # Display image data type
    print("Data type:", image.dtype)

    # Display total number of pixels
    print("Total pixels:", image.shape[0] * image.shape[1])

    # Display one pixel's BGR values
    print("Pixel value:", image[100, 100])
