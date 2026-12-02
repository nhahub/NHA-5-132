"""
Stage 1.5 — Phase A: Controlled Vision Benchmark Harness (Read-Only)
Evaluates detection & tracking configurations on representative factory videos.
"""

import argparse
import json
import os
import statistics
import time
from typing import Any, Dict, List, Optional

os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")

import cv2
import numpy as np
import psutil
from ultralytics import YOLO

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODEL_PATH = os.path.join(BASE_DIR, "aitrackingsystem", "aitrackingsystem", "yolov8n.pt")


def apply_clahe(frame: np.ndarray) -> np.ndarray:
    lab = cv2.cvtColor(frame, cv2.COLOR_BGR2LAB)
    l_chan, a_chan, b_chan = cv2.split(lab)
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    l_eq = clahe.apply(l_chan)
    return cv2.cvtColor(cv2.merge((l_eq, a_chan, b_chan)), cv2.COLOR_LAB2BGR)


def run_experiment(
    name: str,
    video_paths: List[str],
    imgsz: int,
    conf: float,
    iou: float,
    frame_stride: int,
    tracker_cfg: str,
    track_buffer_frames: int,
    use_clahe: bool = False,
) -> Dict[str, Any]:
    process = psutil.Process(os.getpid())
    latencies_ms: List[float] = []
    cpu_samples: List[float] = []
    ram_samples_mb: List[float] = []

    total_video_frames = 0
    total_tracked_frames = 0
    total_video_duration_sec = 0.0
    total_processing_sec = 0.0
    total_detections = 0
    all_track_lifespans: List[int] = []

    # Prime cpu_percent measurement
    process.cpu_percent(interval=None)

    for vpath in video_paths:
        model = YOLO(MODEL_PATH)
        cap = cv2.VideoCapture(vpath)
        if not cap.isOpened():
            return {"name": name, "error": f"Cannot open video: {vpath}"}

        video_fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
        if video_fps <= 0 or video_fps > 120:
            video_fps = 25.0

        track_frames_seen: Dict[int, int] = {}
        frame_idx = 0
        v_start = time.perf_counter()

        while True:
            ret, frame = cap.read()
            if not ret:
                break
            frame_idx += 1
            total_video_frames += 1

            if frame_stride > 1 and (frame_idx % frame_stride != 1):
                continue

            proc_frame = apply_clahe(frame) if use_clahe else frame
            t0 = time.perf_counter()
            results = model.track(
                proc_frame,
                persist=True,
                classes=[0],
                conf=conf,
                iou=iou,
                imgsz=imgsz,
                tracker=tracker_cfg,
                verbose=False,
            )
            dt_ms = (time.perf_counter() - t0) * 1000.0
            latencies_ms.append(dt_ms)
            total_tracked_frames += 1

            boxes = results[0].boxes
            if boxes is not None and len(boxes) > 0:
                total_detections += len(boxes)
                for idx, box in enumerate(boxes):
                    tid = int(box.id[0].item()) if box.id is not None else -(idx + 1)
                    track_frames_seen[tid] = track_frames_seen.get(tid, 0) + 1

            if total_tracked_frames % 10 == 0:
                cpu_samples.append(process.cpu_percent(interval=None))
                ram_samples_mb.append(process.memory_info().rss / (1024 * 1024))

        total_processing_sec += time.perf_counter() - v_start
        total_video_duration_sec += frame_idx / video_fps
        cap.release()

        all_track_lifespans.extend(track_frames_seen.values())

    avg_latency_ms = statistics.mean(latencies_ms) if latencies_ms else 0.0
    p95_latency_ms = float(np.percentile(latencies_ms, 95)) if latencies_ms else 0.0
    effective_fps = total_tracked_frames / total_processing_sec if total_processing_sec > 0 else 0.0
    stream_fps = total_video_frames / total_processing_sec if total_processing_sec > 0 else 0.0

    track_count = len(all_track_lifespans)
    avg_lifespan = statistics.mean(all_track_lifespans) if all_track_lifespans else 0.0
    short_tracks = sum(1 for x in all_track_lifespans if x < 10)
    frag_ratio = (short_tracks / track_count) if track_count > 0 else 0.0

    # Buffer duration calculations:
    # 1) Video-time buffer: (track_buffer_frames * frame_stride) / avg_video_fps
    avg_video_fps = total_video_frames / total_video_duration_sec if total_video_duration_sec > 0 else 25.0
    video_time_buffer_sec = (track_buffer_frames * frame_stride) / avg_video_fps
    # 2) Real processing-time buffer: track_buffer_frames / effective_tracker_fps
    real_proc_buffer_sec = (track_buffer_frames / effective_fps) if effective_fps > 0 else 0.0

    return {
        "name": name,
        "config": {
            "model": "yolov8n.pt",
            "imgsz": imgsz,
            "conf": conf,
            "iou": iou,
            "stride": frame_stride,
            "tracker": os.path.basename(tracker_cfg),
            "track_buffer_frames": track_buffer_frames,
            "clahe": use_clahe,
        },
        "tracker_fps": round(effective_fps, 2),
        "stream_fps": round(stream_fps, 2),
        "avg_latency_ms": round(avg_latency_ms, 1),
        "p95_latency_ms": round(p95_latency_ms, 1),
        "avg_cpu_pct": round(statistics.mean(cpu_samples), 1) if cpu_samples else round(process.cpu_percent(interval=None), 1),
        "peak_ram_mb": round(max(ram_samples_mb), 1) if ram_samples_mb else round(process.memory_info().rss / (1024 * 1024), 1),
        "total_detections": total_detections,
        "track_count": track_count,
        "avg_track_lifespan_updates": round(avg_lifespan, 1),
        "short_tracks_lt10": short_tracks,
        "fragmentation_ratio": round(frag_ratio, 3),
        "video_time_buffer_sec": round(video_time_buffer_sec, 2),
        "real_proc_buffer_sec": round(real_proc_buffer_sec, 2),
        "precision": "Pending Ground Truth Annotation",
        "recall": "Pending Ground Truth Annotation",
        "idf1": "Pending Ground Truth Annotation",
    }


def main():
    parser = argparse.ArgumentParser(description="Stage 1.5 Phase A Vision Benchmark")
    parser.add_argument("--videos", nargs="*", help="Paths to test videos")
    args = parser.parse_args()

    if args.videos:
        videos = args.videos
    else:
        up_dir = os.path.join(BASE_DIR, "uploaded_videos")
        videos = [
            os.path.join(up_dir, f)
            for f in sorted(os.listdir(up_dir))
            if f.lower().endswith((".mp4", ".avi", ".mov", ".mkv"))
        ]

    if not videos:
        raise RuntimeError("No videos found to benchmark.")

    bytetrack_cfg = os.path.join(BASE_DIR, "configs", "trackers", "bytetrack_factory.yaml")
    botsort_cfg = os.path.join(BASE_DIR, "configs", "trackers", "botsort_factory.yaml")

    # Create temporary ReID-enabled variant of botsort_factory.yaml in memory/temp if needed
    botsort_reid_cfg = os.path.join(BASE_DIR, "configs", "trackers", "_tmp_botsort_reid.yaml")
    with open(botsort_cfg, "r", encoding="utf-8") as f:
        reid_yaml = f.read().replace("with_reid: False", "with_reid: True")
    with open(botsort_reid_cfg, "w", encoding="utf-8") as f:
        f.write(reid_yaml)

    experiments = [
        ("1. Baseline (current)", 640, 0.22, 0.70, 2, "botsort.yaml", 30, False),
        ("2. No frame-skip (stride=1)", 640, 0.22, 0.70, 1, "botsort.yaml", 30, False),
        ("3. Static BoT-SORT (gmc=none, buf=60)", 640, 0.25, 0.70, 1, botsort_cfg, 60, False),
        ("4. ByteTrack (buf=60)", 640, 0.25, 0.70, 1, bytetrack_cfg, 60, False),
        ("5. Higher Res (imgsz=960, ByteTrack)", 960, 0.25, 0.70, 1, bytetrack_cfg, 60, False),
        ("6. NMS IoU=0.55 (imgsz=960, ByteTrack)", 960, 0.25, 0.55, 1, bytetrack_cfg, 60, False),
        ("7. BoT-SORT + ReID (imgsz=960)", 960, 0.25, 0.55, 1, botsort_reid_cfg, 60, False),
        ("8. CLAHE + ByteTrack (imgsz=960)", 960, 0.25, 0.55, 1, bytetrack_cfg, 60, True),
    ]

    results = []
    try:
        for exp in experiments:
            print(f"Running: {exp[0]} ...", flush=True)
            exp_name, imgsz, conf, iou, stride, tracker_cfg, buf, clahe = exp
            res = run_experiment(
                name=exp_name,
                video_paths=videos,
                imgsz=imgsz,
                conf=conf,
                iou=iou,
                frame_stride=stride,
                tracker_cfg=tracker_cfg,
                track_buffer_frames=buf,
                use_clahe=clahe,
            )
            results.append(res)
    finally:
        if os.path.exists(botsort_reid_cfg):
            os.remove(botsort_reid_cfg)

    print("\n=== PRELIMINARY BENCHMARK RESULTS (JSON) ===")
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
