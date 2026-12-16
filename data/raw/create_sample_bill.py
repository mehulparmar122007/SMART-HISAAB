
from pathlib import Path
import cv2
import numpy as np

# Create a white image
image = np.ones((600, 800, 3), dtype=np.uint8) * 255

# Add bill text
cv2.putText(image, "SMART HISAAB", (220, 80),
            cv2.FONT_HERSHEY_SIMPLEX, 1.5, (0, 0, 0), 3)

cv2.putText(image, "Item       Quantity       Price", (80, 180),
            cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 0, 0), 2)

cv2.putText(image, "Rice       2 kg           120", (80, 250),
            cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 0, 0), 2)

cv2.putText(image, "Wheat      1 kg            45", (80, 320),
            cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 0, 0), 2)

cv2.putText(image, "Sugar      3 kg           135", (80, 390),
            cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 0, 0), 2)

cv2.putText(image, "Total: Rs. 300", (80, 490),
            cv2.FONT_HERSHEY_SIMPLEX, 1, (0, 0, 0), 2)

# Save the image
output_path = Path(__file__).resolve().parent / "sample_bill.png"
if not cv2.imwrite(str(output_path), image):
    raise RuntimeError(f"Failed to save sample bill to {output_path}")

print("Sample bill created successfully!")

