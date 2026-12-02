import math
from datetime import datetime, timedelta
from sqlalchemy.orm import Session
import db


def is_point_in_polygon(x: float, y: float, polygon: list) -> bool:
    """التحقق هندسيًا هل النقطة (x, y) تقع داخل مضلع المنطقة المحظورة"""
    if len(polygon) < 3:
        return False
    inside = False
    n = len(polygon)
    p1x, p1y = polygon[0]
    for i in range(1, n + 1):
        p2x, p2y = polygon[i % n]
        if y > min(p1y, p2y):
            if y <= max(p1y, p2y):
                if x <= max(p1x, p2x):
                    if p1y != p2y:
                        xinters = (y - p1y) * (p2x - p1x) / (p2y - p1y) + p1x
                    if p1x == p2x or x <= xinters:
                        inside = not inside
        p1x, p1y = p2x, p2y
    return inside


def create_alert_if_not_duplicate(
    database: Session, camera_id: int, track_id: int, event_type: str, zone_id: int = None
):
    """منع تكرار نفس التنبيه لنفس الشخص خلال دقيقتين"""
    cooldown = datetime.utcnow() - timedelta(minutes=2)
    existing = (
        database.query(db.Incident)
        .filter(
            db.Incident.camera_id == camera_id,
            db.Incident.track_id == track_id,
            db.Incident.event_type == event_type,
            db.Incident.zone_id == zone_id,
            db.Incident.status == "open",
            db.Incident.timestamp >= cooldown,
        )
        .first()
    )
    if not existing:
        alert = db.Incident(
            camera_id=camera_id,
            zone_id=zone_id,
            track_id=track_id,
            event_type=event_type,
            status="open",
        )
        database.add(alert)
        database.commit()
        return event_type
    return None


def evaluate_tracking_rules(
    database: Session, camera_id: int, track_id: int, position: list, inactivity_limit_sec: int = 60
) -> list:
    """تقييم كل القواعد السلوكية عند وصول إحداثيات جديدة"""
    triggered_alerts = []
    x, y = position[0], position[1]
    now = datetime.utcnow()

    # 1. فحص المناطق المحظورة ومدة البقاء
    active_zones = database.query(db.RedZone).filter(db.RedZone.is_active == True).all()
    for zone in active_zones:
        if is_point_in_polygon(x, y, zone.points):
            # أ) دخول منطقة محظورة
            if zone.zone_type == "restricted":
                alert = create_alert_if_not_duplicate(
                    database, camera_id, track_id, "unauthorized_entry", zone.id
                )
                if alert:
                    triggered_alerts.append(alert)

            # ب) تجاوز مدة البقاء المسموحة (Dwell Time)
            elif zone.zone_type == "dwell":
                first_seen = (
                    database.query(db.TrackingLog)
                    .filter(
                        db.TrackingLog.camera_id == camera_id,
                        db.TrackingLog.track_id == track_id,
                    )
                    .order_by(db.TrackingLog.timestamp.asc())
                    .first()
                )
                if first_seen and (now - first_seen.timestamp).total_seconds() >= zone.max_dwell_seconds:
                    alert = create_alert_if_not_duplicate(
                        database, camera_id, track_id, "excessive_dwell", zone.id
                    )
                    if alert:
                        triggered_alerts.append(alert)

    # 2. فحص الخمول (عدم الحركة لفترة طويلة)
    past_time = now - timedelta(seconds=inactivity_limit_sec)
    old_log = (
        database.query(db.TrackingLog)
        .filter(
            db.TrackingLog.camera_id == camera_id,
            db.TrackingLog.track_id == track_id,
            db.TrackingLog.timestamp <= past_time,
        )
        .order_by(db.TrackingLog.timestamp.desc())
        .first()
    )
    if old_log:
        distance = math.hypot(x - old_log.position[0], y - old_log.position[1])
        if distance < 5.0:  # تحرك أقل من 5 بكسل خلال المدة المحددة
            alert = create_alert_if_not_duplicate(database, camera_id, track_id, "inactivity")
            if alert:
                triggered_alerts.append(alert)

    return triggered_alerts
