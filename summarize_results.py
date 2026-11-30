#!/usr/bin/env python3
"""Build a report-ready CSV from one or more run_lab.py result folders."""

import argparse
import csv
import json
from pathlib import Path
import re


FIELDS = [
    "run_dir", "complete", "valid_for_comparison", "mode", "kind",
    "generator", "load_rate", "duration_s", "voice_rx_bitrate_bps",
    "voice_rx_packets", "voice_rx_lost_packets", "voice_rx_loss_pct",
    "voice_rx_jitter_ms", "rtt_avg_ms", "peak_active_pps",
    "peak_active_bps", "validity_note", "t0_s", "t1_s", "t2_s", "t3_s", "t4_s",
    "t2_minus_t0_s", "t3_minus_t0_s", "t4_minus_t0_s", "t4_status",
]


def read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def receiver_summary(voice):
    server = voice.get("server_output_json") if isinstance(voice, dict) else None
    if isinstance(server, str):
        try:
            server = json.loads(server)
        except json.JSONDecodeError:
            return {}
    if not isinstance(server, dict):
        return {}
    end = server.get("end") or {}
    summary = end.get("sum_received") or end.get("sum") or {}
    return summary if isinstance(summary, dict) else {}


def read_windows(path):
    values = []
    try:
        with path.open(newline="", encoding="utf-8") as stream:
            for row in csv.DictReader(stream):
                if row.get("phase") != "active":
                    continue
                try:
                    values.append((float(row["pps"]), float(row["bps"])))
                except (KeyError, TypeError, ValueError):
                    continue
    except OSError:
        pass
    return values


def read_events(path):
    events = []
    try:
        with path.open(encoding="utf-8") as stream:
            for line in stream:
                try:
                    event = json.loads(line).get("event")
                    if event:
                        events.append(event)
                except (json.JSONDecodeError, AttributeError):
                    continue
    except OSError:
        pass
    return events


def read_rtt_average(path):
    try:
        output = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    match = re.search(
        r"(?:rtt|round-trip)\s+min/avg/max/(?:mdev|stddev)\s*=\s*"
        r"[0-9.]+/([0-9.]+)/[0-9.]+/[0-9.]+\s*ms",
        output,
        re.IGNORECASE,
    )
    return float(match.group(1)) if match else None


def elapsed(timestamps, name):
    value = timestamps.get(name)
    if isinstance(value, dict):
        return value.get("elapsed_monotonic_s")
    return None


def difference(later, earlier):
    if later is None or earlier is None:
        return None
    return round(float(later) - float(earlier), 6)


def summarize(run_dir):
    config = read_json(run_dir / "config.json") or {}
    voice = read_json(run_dir / "voice.json") or {}
    rx = receiver_summary(voice)
    timestamps = read_json(run_dir / "timestamps.json") or {}
    events = read_events(run_dir / "events.jsonl")
    active = read_windows(run_dir / "windows.csv")
    t0, t1, t2, t3, t4 = (elapsed(timestamps, name)
                          for name in ("t0", "t1", "t2", "t3", "t4"))
    kind = config.get("kind", "")
    complete = "measurement_end" in events
    peak_active_bps = max((item[1] for item in active), default=None)
    if not complete:
        validity_note = "incomplete_run"
    elif not rx:
        validity_note = "missing_receiver_summary"
    elif kind != "none" and t0 is None:
        validity_note = "load_not_captured"
    elif kind == "attack" and (peak_active_bps is None or peak_active_bps <= 10_000_000):
        validity_note = "attack_not_above_10mbit_bottleneck"
    else:
        validity_note = "ok"
    valid = validity_note == "ok"
    t4_status = next((event for event in events if event.startswith("t4_")), "")
    if not t4_status and complete:
        t4_status = "not_recorded"
    return {
        "run_dir": str(run_dir),
        "complete": complete,
        "valid_for_comparison": valid,
        "mode": config.get("mode", ""),
        "kind": kind,
        "generator": config.get("generator", ""),
        "load_rate": config.get("load_rate", ""),
        "duration_s": config.get("duration", ""),
        "voice_rx_bitrate_bps": rx.get("bits_per_second"),
        "voice_rx_packets": rx.get("packets"),
        "voice_rx_lost_packets": rx.get("lost_packets"),
        "voice_rx_loss_pct": rx.get("lost_percent"),
        "voice_rx_jitter_ms": rx.get("jitter_ms"),
        "rtt_avg_ms": read_rtt_average(run_dir / "ping.log"),
        "peak_active_pps": max((item[0] for item in active), default=None),
        "peak_active_bps": peak_active_bps,
        "validity_note": validity_note,
        "t0_s": t0,
        "t1_s": t1,
        "t2_s": t2,
        "t3_s": t3,
        "t4_s": t4,
        "t2_minus_t0_s": difference(t2, t0),
        "t3_minus_t0_s": difference(t3, t0),
        "t4_minus_t0_s": difference(t4, t0),
        "t4_status": t4_status,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path,
                        help="un dossier d’essai ou le dossier racine des résultats")
    parser.add_argument("--out", type=Path, required=True,
                        help="chemin du CSV de synthèse à créer")
    args = parser.parse_args()
    if not args.results.is_dir():
        parser.error(f"dossier de résultats introuvable : {args.results}")
    if args.out.exists():
        parser.error(f"le CSV existe déjà ; choisir un autre chemin : {args.out}")

    run_dirs = sorted({path.parent for path in args.results.rglob("config.json")})
    if not run_dirs:
        parser.error(f"aucun config.json trouvé sous {args.results}")
    rows = [summarize(run_dir) for run_dir in run_dirs]
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    complete = sum(row["complete"] for row in rows)
    print(f"Synthèse créée : {args.out} ({complete}/{len(rows)} essais terminés)")


if __name__ == "__main__":
    main()
