"""Human-edited configuration is YAML. Snapshots and task artifacts stay JSON."""
import math
import os
from pathlib import Path

try:
    import yaml
except ModuleNotFoundError as exc:
    from capabilities.artifacts import HarnessError
    raise HarnessError("配置文件需要 PyYAML，请执行 python3 -m pip install -r framework/requirements.txt") from exc


class _Loader(getattr(yaml, "CSafeLoader", yaml.SafeLoader)):
    workflow = False

    def construct_mapping(self, node, deep=False):
        # PyYAML otherwise silently lets the last declaration win.
        if not isinstance(node, yaml.MappingNode):
            raise ValueError("配置 YAML 映射格式错误")
        result = {}
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            line = key_node.start_mark.line + 1
            if not isinstance(key, str):
                raise ValueError(f"第 {line} 行的字段名必须是字符串")
            if key in result:
                raise ValueError(f"第 {line} 行重复定义了 {key}")
            value = self.construct_object(value_node, deep=deep)
            if self.workflow and key in ("from", "to") and not isinstance(value, str):
                raise ValueError(f"第 {line} 行的 {key} 需要用引号括起任务编号")
            result[key] = value
        return result


class _WorkflowLoader(_Loader):
    workflow = True


def config_path(directory, name):
    """Never silently shadow a legacy configuration, even a broken link."""
    path = Path(directory) / (name + ".yaml")
    legacy = path.with_suffix(".json")
    if not os.path.lexists(legacy):
        return path
    if os.path.lexists(path):
        raise ValueError(f"{path.name} 与 {legacy.name} 同时存在，请只保留一份")
    return legacy


def loads(text, *, workflow=False):
    try:
        data = yaml.load(text, Loader=_WorkflowLoader if workflow else _Loader)
        # Reject cyclic or excessively expanded aliases before snapshotting to JSON.
        remaining = max(4096, 4 * len(text))

        def check(value):
            nonlocal remaining
            remaining -= 1
            if remaining < 0:
                raise ValueError("配置 YAML 引用展开过大")
            if isinstance(value, (dict, list)):
                for child in value.values() if isinstance(value, dict) else value:
                    check(child)
            elif isinstance(value, float):
                if not math.isfinite(value):
                    raise ValueError("配置不接受非有限数值")
            elif value is not None and type(value) not in (str, int, bool):
                raise ValueError("配置只支持字符串、数字、布尔值、空值、列表和映射")

        check(data)
        return data
    except RecursionError as exc:
        raise ValueError("配置 YAML 包含循环引用或嵌套过深") from exc
    except (yaml.YAMLError, OverflowError, KeyError, IndexError, TypeError, AttributeError) as exc:
        raise ValueError(str(exc)) from exc


class _Dumper(yaml.SafeDumper):
    def increase_indent(self, flow=False, indentless=False):
        # Indent list items below their key, including handoffs and scope rows.
        return super().increase_indent(flow, indentless=False)


def dumps(data):
    return yaml.dump(data, Dumper=_Dumper, allow_unicode=True, sort_keys=False)
