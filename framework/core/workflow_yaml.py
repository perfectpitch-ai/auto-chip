"""YAML for human-edited workflows. Keep the resulting configuration JSON-compatible."""
try:
    import yaml
except ModuleNotFoundError as exc:
    from .artifacts import HarnessError
    raise HarnessError("工作流需要 PyYAML，请执行 python3 -m pip install -r framework/requirements.txt") from exc


class _Loader(getattr(yaml, "CSafeLoader", yaml.SafeLoader)):
    def construct_mapping(self, node, deep=False):
        # PyYAML otherwise silently lets the last declaration win.
        if not isinstance(node, yaml.MappingNode):
            raise ValueError("工作流 YAML 映射格式错误")
        result = {}
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            line = key_node.start_mark.line + 1
            if not isinstance(key, str):
                raise ValueError(f"第 {line} 行的字段名必须是字符串")
            if key in result:
                raise ValueError(f"第 {line} 行重复定义了 {key}")
            value = self.construct_object(value_node, deep=deep)
            if key in ("from", "to") and not isinstance(value, str):
                raise ValueError(f"第 {line} 行的 {key} 需要用引号括起任务编号")
            result[key] = value
        return result


def loads(text):
    try:
        data = yaml.load(text, Loader=_Loader)
        # Reject cyclic or excessively expanded aliases before snapshotting to JSON.
        remaining = max(4096, 4 * len(text))

        def check(value):
            nonlocal remaining
            remaining -= 1
            if remaining < 0:
                raise ValueError("工作流 YAML 引用展开过大")
            if isinstance(value, (dict, list)):
                for child in value.values() if isinstance(value, dict) else value:
                    check(child)
            elif value is not None and type(value) not in (str, int, bool):
                raise ValueError("工作流只支持字符串、整数、布尔值、空值、列表和映射")

        check(data)
        return data
    except RecursionError as exc:
        raise ValueError("工作流 YAML 包含循环引用或嵌套过深") from exc
    except (yaml.YAMLError, OverflowError, KeyError, IndexError, TypeError, AttributeError) as exc:
        raise ValueError(str(exc)) from exc


def dumps(data):
    return yaml.safe_dump(data, allow_unicode=True, sort_keys=False)
