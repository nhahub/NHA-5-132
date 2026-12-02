import time
import cv2
import numpy as np
import supervision as sv
from ultralytics import YOLO

# 1. تحميل الموديل وتحديد وقت التحذير
model = YOLO("yolov8n.pt")
ALERT_THRESHOLD = 5

# 2. فتح الفيديو وقراءة أبعاده الحقيقية (العرض والطول)
cap = cv2.VideoCapture("video.mp4")
width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))

# 3. تحديد المنطقة الممنوعة كنسبة من أبعاد الفيديو (الجزء الأيسر السفلي مكان وقوف الأشخاص)
ZONE_POLYGON = np.array([
    [int(width * 0.05), int(height * 0.45)],  # أعلى اليسار
    [int(width * 0.45), int(height * 0.45)],  # أعلى اليمين
    [int(width * 0.45), int(height * 0.98)],  # أسفل اليمين (ممتد لأسفل الشاشة)
    [int(width * 0.05), int(height * 0.98)]   # أسفل اليسار
])

# 4. تجهيز أدوات المنطقة والرسم
zone = sv.PolygonZone(polygon=ZONE_POLYGON)
zone_annotator = sv.PolygonZoneAnnotator(zone=zone, color=sv.Color.RED, thickness=2)
box_annotator = sv.BoxAnnotator()
label_annotator = sv.LabelAnnotator()

entry_times = {}

while True:
    ret, frame = cap.read()
    if not ret:
        break

    # 5. اكتشاف وتتبع جميع الأشخاص
    results = model.track(frame, persist=True, classes=[0], verbose=False)
    detections = sv.Detections.from_ultralytics(results[0])

    # 6. فحص من بداخل المنطقة (بدون حذف الباقي من العرض)
    is_in_zone = zone.trigger(detections=detections)

    current_ids_in_zone = set()
    labels = []
    alert_triggered = False

    # 7. المرور على كل شخص مكتشف (سواء داخل المنطقة أو خارجها)
    if detections.tracker_id is not None:
        for tracker_id, in_zone in zip(detections.tracker_id, is_in_zone):
            if in_zone:
                current_ids_in_zone.add(tracker_id)

                if tracker_id not in entry_times:
                    entry_times[tracker_id] = time.time()

                dwell_time = int(time.time() - entry_times[tracker_id])

                if dwell_time >= ALERT_THRESHOLD:
                    alert_triggered = True
                    labels.append(f"ID:{tracker_id} | {dwell_time}s [WARNING]")
                else:
                    labels.append(f"ID:{tracker_id} | {dwell_time}s")
            else:
                labels.append(f"ID:{tracker_id} (Outside)")

    # 8. تصفير عداد من غادر المنطقة
    for saved_id in list(entry_times.keys()):
        if saved_id not in current_ids_in_zone:
            del entry_times[saved_id]

    # 9. الرسم على الصورة
    annotated_frame = zone_annotator.annotate(scene=frame.copy())
    annotated_frame = box_annotator.annotate(scene=annotated_frame, detections=detections)
    annotated_frame = label_annotator.annotate(scene=annotated_frame, detections=detections, labels=labels)

    if alert_triggered:
        cv2.putText(
            annotated_frame,
            "WARNING: PERSON STANDING TOO LONG!",
            (30, 50),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.9,
            (0, 0, 255),
            3
        )

    cv2.imshow("AI Tracking System", annotated_frame)
    if cv2.waitKey(1) & 0xFF == ord("q"):
        break

cap.release()
cv2.destroyAllWindows()