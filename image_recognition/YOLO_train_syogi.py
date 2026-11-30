from ultralytics import YOLO
if __name__ == "__main__":
    model = YOLO('yolo11s.pt')
    model.train(data='./data.yaml',epochs=32, imgsz=640)