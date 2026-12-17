"""Offline forecast and evaluation. Nothing is sent to a service."""
import argparse
import json
from pathlib import Path

import numpy as np

from telemetry.sfl_model import forecast, header
from telemetry.sfl_chassis import pool, ideal, predict_body, extended, assess


def summary(curves):
    time, speed, yaw, lat = np.moveaxis(curves, 1, 0)
    return {
        "lap": float(np.median(time[:, -1])),
        "top": float(np.median(speed.max(axis=1))*3.6),
        "laps": len(time),
        "sector": np.median(np.diff(time[:, ::90], axis=1), axis=0).round(5).tolist(),
        "profile": (np.median(curves,axis=0)*np.array([1,3.6,1,1])[:,None]).round(5).tolist()
    }


def evaluate(prediction, observed):
    result = summary(prediction)
    target = np.median(prediction,axis=0)
    error = np.abs(observed-target)*np.array([1,3.6,1,1])[:,None]
    result["mae"] = np.mean(error,axis=(0,2)).tolist()
    result["lap_mae"] = float(np.mean(np.abs(observed[:,0,-1]-result["lap"])))
    return result


def compare(f, observations):
    if not observations:
        raise ValueError("Keine auswertbaren Zielrunden")
    actual = np.stack([r[:4] for _,r in observations])
    out = dict(actual=summary(actual), kept=[int(n) for n,_ in observations],
               params=f["params"].tolist(), sessions=len(f["counts"]),
               all=[evaluate(m,actual) for m in f["models"]])
    i = int(f["previous"])
    if i>=0:
        start = sum(f["counts"][:i])
        out["earlier"] = [evaluate(m[start:start+f["counts"][i]],actual)
                          for m in f["models"]]
    return out


def report(root, path, output):
    prediction = forecast(Path(root), Path(path))
    target = header(path)
    arrays, labels, same = pool(root, target, Path(path))
    pred = predict_body(arrays[same], prediction, prediction["reference"], target)
    observations = list(extended(path))
    data = compare(prediction, observations)
    data["body"] = assess(pred, np.stack([r for _,r in observations]), target)
    data["ideal"] = ideal(arrays, labels)
    data["matched"] = ideal(arrays[same], labels[same])
    template = Path(__file__).with_name("sfl_report.html").read_text(encoding="utf-8-sig")
    html = template.replace("__DATA__",json.dumps(data, allow_nan=False).replace("<", r"\u003c"))
    with Path(output).open("x", encoding="utf-8") as file:
        file.write(html)
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    report(args.target.parent, args.target, args.output)
