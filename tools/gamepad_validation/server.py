"""FW-HID-004 read-only vehicle validation UI. No hardware or subprocess access.

The root observer alone publishes deployment/<latest-path>/latest-snapshot.json.
This tool only reads those snapshots and records user-guided evidence locally.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

BASE = Path(__file__).resolve().parent
# Match the bench capture layout. All evidence stays under the ignored build tree.
BENCH = BASE.parents[1] / "build" / "new-model"
DEPLOYMENT = BENCH / "deployment"
RESULTS = BENCH / "validation"
HOST, PORT = "127.0.0.1", 8768
FRESH_SECONDS = 2.0
HOLD_SECONDS = 3.0
RELEASE_SECONDS = 1.0
MIN_HOLD_SAMPLES = 3
MIN_RELEASE_SAMPLES = 2
STEPS = [
    {"id": "neutral", "label": "开机回中", "hint": "打开已标定手柄，全部摇杆回中、按键松开，再点击开始本项。", "kind": "neutral"},
    {"id": "forward", "label": "左杆向前", "hint": "只将左杆向前推住，直到页面提示回中。", "kind": "axis", "axis": "ly", "sign": 1},
    {"id": "backward", "label": "左杆向后", "hint": "只将左杆向后推住，直到页面提示回中。", "kind": "axis", "axis": "ly", "sign": -1},
    {"id": "left", "label": "右杆向左", "hint": "只将右杆向左推住，直到页面提示回中。", "kind": "axis", "axis": "rx", "sign": -1},
    {"id": "right", "label": "右杆向右", "hint": "只将右杆向右推住，直到页面提示回中。", "kind": "axis", "axis": "rx", "sign": 1},
    {"id": "l1", "label": "L1", "hint": "回中后只按住 L1，直到页面提示松开。线速度档将增加一级。", "kind": "button", "mask": 16384, "rawMask": 64, "level": "velocityLevel", "delta": 1},
    {"id": "l2", "label": "L2", "hint": "回中后只按住 L2，直到页面提示松开。线速度档将减少一级。", "kind": "button", "mask": 1, "rawMask": 256, "level": "velocityLevel", "delta": -1},
    {"id": "r1", "label": "R1", "hint": "回中后只按住 R1，直到页面提示松开。转向档将增加一级。", "kind": "button", "mask": 32768, "rawMask": 128, "level": "turnLevel", "delta": 1},
    {"id": "r2", "label": "R2", "hint": "回中后只按住 R2，直到页面提示松开。转向档将减少一级。", "kind": "button", "mask": 2, "rawMask": 512, "level": "turnLevel", "delta": -1},
    {"id": "select", "label": "SELECT", "hint": "回中后只按住 SELECT，直到页面提示松开。本项仅验证按键输入。", "kind": "button", "mask": 4, "rawMask": 1024},
    {"id": "start", "label": "START", "hint": "回中后只按住 START，直到页面提示松开。通常会有一次蜂鸣，页面仅验证按键输入。", "kind": "button", "mask": 8, "rawMask": 2048},
    {"id": "poweroff", "label": "推杆关机归零", "hint": "先将左杆向前推住。页面确认持续前进请求后，再按页面提示关机。", "kind": "poweroff", "axis": "ly", "sign": 1},
]


def wall():
    return dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).isoformat()


def numeric(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def epoch(value):
    parsed = dt.datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError("快照时间必须带时区")
    return parsed.timestamp()


def atom_json(path, value):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def validate_snapshot(sample):
    if not isinstance(sample, dict):
        raise ValueError("快照必须是对象")
    stamp = epoch(sample["capturedAt"])
    for field in ("profile", "hostState", "accepted", "activeChannel", "speedRequest", "turnRequest"):
        if not numeric(sample[field]):
            raise ValueError("快照字段无效: " + field)
    if not isinstance(sample.get("channels"), list) or len(sample["channels"]) != 2:
        raise ValueError("需要两个通道的观测数据")
    for expected, channel in enumerate(sample["channels"]):
        if channel.get("channel") != expected:
            raise ValueError("通道编号必须为 0、1")
        for field in ("accepted", "rawButtons", "buttons", "hat", "lx", "ly", "rx", "ry"):
            if not numeric(channel[field]):
                raise ValueError("通道字段无效: " + field)
    json.dumps(sample, allow_nan=False)
    return stamp


class Engine:
    def __init__(self, base=RESULTS):
        self.base = base
        self.folder = None
        self.latest = None
        self.latest_ref = None
        self.error = "等待采集端发布快照"
        self.phase = "ready"
        self.index = 0
        self.channel = None
        self.results = []
        self.events = []
        self.sample_refs = []
        self.last_key = None
        self.last_stamp = None
        self.last_counters = None
        self.phase_started = 0.0
        self.started_at = None
        self.off_confirmed_at = None
        self.baseline = None
        self.run_deployment = None
        self.seen_action = None
        self.progress = {"seconds": 0.0, "samples": 0}
        self.streak = []
        self.notes = []
        self.fatal = None

    def event(self, name, **values):
        self.events.append({"at": wall(), "event": name, **values})

    def reset_streak(self):
        self.streak = []
        self.progress = {"seconds": 0.0, "samples": 0}

    def fresh(self, now):
        if self.latest is None:
            return False
        age = now - epoch(self.latest["capturedAt"])
        return -0.2 <= age <= FRESH_SECONDS and self.error is None

    def ready_input(self, now):
        return self.fatal is None and self.fresh(now) and self.latest["profile"] == 4 and self.latest["hostState"] == 11

    @staticmethod
    def neutral_channel(channel):
        return all(abs(channel[axis]) <= 10 for axis in ("lx", "ly", "rx", "ry")) and channel["rawButtons"] == 0 and channel["buttons"] == 0 and channel["hat"] == 0

    @staticmethod
    def zero(sample):
        return abs(sample["speedRequest"]) < 0.001 and abs(sample["turnRequest"]) < 0.001

    def neutral(self, sample, poweroff=False):
        if not self.zero(sample) or sample["activeChannel"] != 255:
            return False
        if poweroff:
            # Timeout clears publishing even if the last captured channel axes
            # remain held. This confirms request zero, not RF link diagnosis.
            return True
        return all(self.neutral_channel(c) for c in sample["channels"])

    def action(self, sample, step):
        owner = sample["activeChannel"]
        if owner not in (0, 1) or (self.channel is not None and owner != self.channel):
            return False
        channel = sample["channels"][owner]
        info = sample.get("gamepadInfo", {})
        if step["kind"] == "button":
            if "level" in step:
                before = self.baseline.get(step["level"])
                after = sample.get(step["level"])
                expected = max(1, min(5, before + step["delta"])) if numeric(before) else None
                if after != expected:
                    return False
            return channel["buttons"] == step["mask"] and channel["rawButtons"] == step["rawMask"] and info.get("buttons") == step["mask"] and all(abs(channel[a]) <= 10 for a in ("lx", "ly", "rx", "ry")) and channel["hat"] == 0 and self.zero(sample)
        axis, sign = step["axis"], step["sign"]
        request = "speedRequest" if axis == "ly" else "turnRequest"
        other_request = "turnRequest" if axis == "ly" else "speedRequest"
        return channel[axis] * sign >= 50 and info.get(axis, 0) * sign >= 50 and sample[request] * sign > 0.01 and abs(sample[other_request]) < 0.001 and channel["rawButtons"] == 0 and channel["buttons"] == 0 and channel["hat"] == 0 and all(abs(channel[a]) <= 10 for a in ("lx", "ly", "rx", "ry") if a != axis)

    def persist(self):
        if not self.folder:
            return
        atom_json(self.folder / "evidence.json", {"schemaVersion": 1, "requirement": "FW-HID-004", "readOnly": True, "startedAt": self.started_at, "phase": self.phase, "stepIndex": self.index, "selectedChannel": self.channel, "steps": STEPS, "results": self.results, "events": self.events, "samples": self.sample_refs, "notes": self.notes, "limits": "仅核实 MCU 输入、控制请求及人工关机声明；不证明车轮方向、实际行驶、物理停车或 500ms 精确时延。稀疏快照不能排除采样间的瞬时变化。"})

    def command(self, action, now):
        if action == "start":
            if self.phase not in ("ready", "step_done") or self.index >= len(STEPS):
                raise ValueError("当前步骤不能开始")
            if not self.ready_input(now):
                raise ValueError("等待新鲜的 profile4 / HOST_CLASS 快照")
            if not self.neutral(self.latest):
                raise ValueError("请先将两路手柄回中、松开所有按键并等待请求归零")
            if not self.folder:
                self.folder = self.base / ("run-" + dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f"))
                (self.folder / "snapshots").mkdir(parents=True)
                self.started_at = wall()
                self.run_deployment = self.latest_ref["deployment"]
            self.phase = "hold"
            self.phase_started = now
            self.baseline = dict(self.latest)
            self.seen_action = None
            self.reset_streak()
            self.event("step_started", step=STEPS[self.index]["id"])
        elif action == "confirm_off":
            if self.phase != "await_off" or self.seen_action is None:
                raise ValueError("先完成持续前进动作，才能确认关机")
            if not self.fresh(now):
                raise ValueError("采集已过期，请等待恢复后确认")
            self.off_confirmed_at = wall()
            self.phase = "off_zero"
            self.phase_started = now
            self.reset_streak()
            self.event("user_confirmed_power_off_before_stick_release", actionEvidence=self.seen_action)
        elif action == "pause":
            if self.phase not in ("hold", "release", "await_off", "off_zero"):
                raise ValueError("当前没有进行中的步骤")
            self.phase = "ready"
            self.reset_streak()
            self.event("step_paused", step=STEPS[self.index]["id"])
        else:
            raise ValueError("未知操作")
        self.persist()

    def fail_feed(self, message):
        self.error = message
        self.reset_streak()

    def accept(self, sample, source, now):
        if self.fatal is not None:
            self.fail_feed(self.fatal)
            return
        stamp = validate_snapshot(sample)
        key = (source["deployment"], sample.get("tag"), sample["capturedAt"])
        self.latest = sample
        self.latest_ref = source
        self.error = None
        if not self.fresh(now):
            self.reset_streak()
            return
        if key == self.last_key:
            return
        previous_stamp = self.last_stamp
        previous_counters = self.last_counters
        self.last_key = key
        self.last_stamp = stamp
        self.last_counters = [c["accepted"] for c in sample["channels"]]
        if self.phase == "complete":
            return
        if self.folder:
            if source["deployment"] != self.run_deployment:
                self.fatal = "烧录会话已变化，请停止本轮验证并重新启动页面服务"
                self.fail_feed(self.fatal)
                return
            number = len(self.sample_refs)
            target = self.folder / "snapshots" / f"{number:06d}.json"
            atom_json(target, sample)
            ref = {"file": str(target.relative_to(self.folder)), "sha256": hashlib.sha256(target.read_bytes()).hexdigest(), "source": source, "capturedAt": sample["capturedAt"], "tag": sample.get("tag"), "step": self.index, "phase": self.phase}
            self.sample_refs.append(ref)
        else:
            ref = source
        if previous_stamp is not None and (stamp <= previous_stamp or stamp - previous_stamp > FRESH_SECONDS):
            self.reset_streak()
        if previous_counters and any(now_count < old for now_count, old in zip(self.last_counters, previous_counters)):
            self.fatal = "报告计数回退：可能已重启，请停止本轮验证并重新启动页面服务"
            self.fail_feed(self.fatal)
            return
        if self.phase not in ("hold", "release", "off_zero") or stamp <= self.phase_started:
            self.persist()
            return
        if sample["profile"] != 4 or sample["hostState"] != 11:
            self.fail_feed("目标没有处于新型号正常收包状态")
            return
        step = STEPS[self.index]
        matched = self.neutral(sample, self.phase == "off_zero") if self.phase != "hold" or step["kind"] == "neutral" else self.action(sample, step)
        owner = sample["activeChannel"]
        if matched and self.phase == "hold" and step["kind"] != "neutral" and self.channel is None:
            self.channel = owner
            self.event("channel_selected", channel=owner)
        if matched and self.phase != "off_zero":
            count_channel = self.channel
            if previous_counters is None:
                matched = False
            elif count_channel is None:
                matched = any(a > b for a, b in zip(self.last_counters, previous_counters))
            else:
                matched = self.last_counters[count_channel] > previous_counters[count_channel]
        if not matched:
            self.reset_streak()
            self.persist()
            return
        self.streak.append({"stamp": stamp, "ref": ref, "accepted": self.last_counters})
        elapsed = stamp - self.streak[0]["stamp"]
        self.progress = {"seconds": round(elapsed, 2), "samples": len(self.streak)}
        duration = HOLD_SECONDS if self.phase == "hold" else RELEASE_SECONDS
        minimum = MIN_HOLD_SAMPLES if self.phase == "hold" else MIN_RELEASE_SAMPLES
        if elapsed >= duration and len(self.streak) >= minimum:
            evidence = {"from": self.streak[0]["ref"], "to": ref, "seconds": elapsed, "samples": len(self.streak)}
            if self.phase == "hold" and step["kind"] != "neutral":
                self.seen_action = evidence
                if "level" in step:
                    self.notes.append({"step": step["id"], "field": step["level"], "before": self.baseline.get(step["level"]), "after": sample.get(step["level"]), "expected": max(1, min(5, self.baseline[step["level"]] + step["delta"])), "note": "按键位及档位边沿变更同时验证；满档/最低档按源码限幅。"})
                self.phase = "await_off" if step["kind"] == "poweroff" else "release"
                self.event("action_confirmed", step=step["id"], evidence=evidence)
            else:
                self.results.append({"step": step["id"], "status": "pass", "action": self.seen_action, "zeroOrNeutral": evidence, "powerOffUserConfirmation": self.off_confirmed_at if step["kind"] == "poweroff" else None})
                self.event("step_passed", step=step["id"])
                self.index += 1
                self.phase = "complete" if self.index == len(STEPS) else "step_done"
            self.phase_started = stamp
            self.reset_streak()
        self.persist()

    def status(self, now):
        fresh = self.fresh(now)
        if not fresh:
            self.reset_streak()
        return {"phase": self.phase, "index": self.index, "steps": STEPS, "results": self.results, "channel": self.channel, "latest": self.latest, "fresh": fresh, "age": None if self.latest is None else max(0, round(now - epoch(self.latest["capturedAt"]), 2)), "error": self.error, "progress": self.progress, "folder": str(self.folder) if self.folder else None, "canStart": self.phase in ("ready", "step_done") and self.ready_input(now) and self.neutral(self.latest), "canConfirmOff": self.phase == "await_off" and fresh}


ENGINE = Engine()
LOCK = threading.RLock()


def read_latest():
    pointer = (DEPLOYMENT / "latest-path.txt").read_text(encoding="utf-8-sig").strip()
    folder = (DEPLOYMENT / pointer).resolve()
    if not folder.is_relative_to(DEPLOYMENT.resolve()) or folder == DEPLOYMENT.resolve():
        raise ValueError("快照目录不在本次部署目录内")
    path = folder / "latest-snapshot.json"
    if path.stat().st_size > 128 * 1024:
        raise ValueError("快照大小超限")
    payload = path.read_bytes()
    sample = json.loads(payload)
    validate_snapshot(sample)
    return sample, {"deployment": str(folder), "path": str(path), "sha256": hashlib.sha256(payload).hexdigest()}


def watch():
    while True:
        try:
            sample, source = read_latest()
            with LOCK:
                ENGINE.accept(sample, source, time.time())
        except Exception as error:
            with LOCK:
                ENGINE.fail_feed(f"等待有效快照：{type(error).__name__}: {error}")
        time.sleep(0.2)


class Handler(BaseHTTPRequestHandler):
    def permitted(self, mutation=False):
        if self.client_address[0] != HOST:
            return False
        if self.headers.get("Host") not in (f"{HOST}:{PORT}", f"localhost:{PORT}"):
            return False
        origin = self.headers.get("Origin")
        if origin is not None and origin not in (f"http://{HOST}:{PORT}", f"http://localhost:{PORT}"):
            return False
        return not mutation or origin is not None

    def reply(self, code, content, kind="application/json; charset=utf-8"):
        body = content if isinstance(content, bytes) else json.dumps(content, ensure_ascii=False, allow_nan=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if not self.permitted():
            self.reply(403, {"error": "仅允许本机同源访问"})
            return
        route = urlsplit(self.path).path
        if route == "/api/state":
            with LOCK:
                state = ENGINE.status(time.time())
            self.reply(200, state)
        elif route in ("/", "/app.js", "/style.css"):
            name, kind = {"/": ("index.html", "text/html; charset=utf-8"), "/app.js": ("app.js", "text/javascript; charset=utf-8"), "/style.css": ("style.css", "text/css; charset=utf-8")}[route]
            self.reply(200, (BASE / name).read_bytes(), kind)
        else:
            self.reply(404, {"error": "不存在"})

    def do_POST(self):
        if not self.permitted(True):
            self.reply(403, {"error": "仅允许本机同源操作"})
            return
        if self.path != "/api/action" or self.headers.get("Content-Type", "").split(";")[0] != "application/json":
            self.reply(400, {"error": "请求无效"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 256:
                raise ValueError("请求长度无效")
            payload = json.loads(self.rfile.read(length))
            if set(payload) != {"action"} or not isinstance(payload["action"], str):
                raise ValueError("请求字段无效")
            with LOCK:
                ENGINE.command(payload["action"], time.time())
            self.reply(200, {"ok": True})
        except (ValueError, TypeError, KeyError) as error:
            self.reply(400, {"error": str(error)})

    def log_message(self, *_args):
        pass


def main():
    httpd = ThreadingHTTPServer((HOST, PORT), Handler)
    threading.Thread(target=watch, daemon=True).start()
    print(f"FW-HID-004 read-only page: http://{HOST}:{PORT}/", flush=True)
    print("Only the root observer may access SWD. This server reads JSON only.", flush=True)
    httpd.serve_forever()


if __name__ == "__main__":
    main()
