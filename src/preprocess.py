
import cv2
from pathlib import Path


def preprocess_image(image_path):

    image = cv2.imread(str(image_path))

    if image is None:
        raise FileNotFoundError(f"Image not found: {image_path}")

    resized = cv2.resize(image, None, fx=1.5, fy=1.5)

    gray = cv2.cvtColor(resized, cv2.COLOR_BGR2GRAY)

    blurred = cv2.GaussianBlur(gray, (3, 3), 0)

    threshold = cv2.adaptiveThreshold(
        blurred,
        255,
        cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
        cv2.THRESH_BINARY,
        31,
        10
    )

    return threshold


if __name__ == "__main__":

    BASE_DIR = Path(__file__).resolve().parent.parent

    input_path = BASE_DIR / "data" / "raw" / "sample_bill.png"

    output_dir = BASE_DIR / "data" / "processed"
    output_dir.mkdir(parents=True, exist_ok=True)

    processed_image = preprocess_image(input_path)

    cv2.imwrite(
        str(output_dir / "threshold.png"),
        processed_image
    )

    print("Image preprocessing completed!")
