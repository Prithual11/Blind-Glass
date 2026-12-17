
from ultralytics import YOLO

print("Loading YOLO model...")

model = YOLO("yolo11n.pt")

print("YOLO loaded successfully!")

model.predict(
    source=0,
    show=True,
    conf=0.45,
    imgsz=640
)
