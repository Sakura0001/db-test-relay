"""双向传输只允许枚举和有界整数，通过验证后重建对象。"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PLAN = {
    "scenario": ("只读基线", "并发只读", "连接复用", "短连接", "事务回滚", "并发更新"),
    "focus": ("延迟", "吞吐量", "锁等待", "连接稳定性", "事务一致性"),
    "concurrency": range(1, 5),
    "seconds": range(10, 121),
    "qps": range(1, 11),
}
HALT = ("一致性异常", "实例异常", "执行失败")
RESULT = {
    "signal": ("正常", "延迟偏高", "锁等待", "连接超时", "事务异常", "操作错误") + HALT,
    "operations": range(0, 1201),
    "errors": range(0, 1201),
    "p95_ms": range(0, 120001),
}
FAIL = dict(signal="执行失败", operations=0, errors=0, p95_ms=0)


class Reject(Exception):
    pass


def require(ok):
    if not ok:
        raise Reject("格式、权限或状态检查未通过，已拦截。")


def schema(spec):
    props = {}
    for key, rule in spec.items():
        if isinstance(rule, range):
            props[key] = dict(type="integer", minimum=rule.start, maximum=rule.stop - 1)
        else:
            props[key] = dict(type="string", enum=list(rule))
    return dict(type="object", required=list(spec), properties=props, additionalProperties=False)


def checked(obj, spec, plan=None):
    require(type(obj) is dict and obj.keys() == spec.keys())
    clean = {}
    for key, rule in spec.items():
        value = obj[key]
        kind = int if isinstance(rule, range) else str
        require(type(value) is kind and value in rule)
        clean[key] = value
    if spec is PLAN and clean["scenario"] in ("并发只读", "并发更新"):
        require(clean["concurrency"] >= 2)
    if spec is RESULT:
        require(clean["errors"] <= clean["operations"] <= plan["qps"] * plan["seconds"])
        require(clean["signal"] in HALT or clean["operations"] > 0)
        require(clean["signal"] != "正常" or clean["errors"] == 0)
    return clean


def decode(text, spec, plan=None):
    def unique(pairs):
        require(len(pairs) == len(dict(pairs)))
        return dict(pairs)
    require(type(text) is str and len(text) <= 4096)
    try:
        return checked(json.loads(text, object_pairs_hook=unique), spec, plan)
    except (ValueError, RecursionError):
        raise Reject("JSON 解析失败，已丢弃原文。") from None


def dump(obj):
    return json.dumps(obj, ensure_ascii=False, indent=2)


def fence(obj):
    return '```json\n' + dump(obj) + '\n```'


def read_fence(body, spec, plan=None):
    require(type(body) is str and body.startswith('```json\n') and body.endswith('\n```'))
    return decode(body[8:-4], spec, plan)


def prompt(role, data):
    spec = PLAN if role == "planner" else RESULT
    intro = (ROOT / "prompts" / (role + ".md")).read_text(encoding="utf-8")
    return intro + "\nJSON Schema\n" + dump(schema(spec)) + "\n输入数据\n" + dump(data)
