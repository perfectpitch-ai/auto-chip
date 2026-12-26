"""宿主机认证适配。只把非敏感的 CLI 设置带入运行基线。"""
import json
import os
from pathlib import Path
import re
import stat
from urllib.parse import urlsplit

OPENAI_BASE_URL = "https://api.openai.com/v1"
DEFAULT_CODEX_MODEL = "gpt-6.3-astra"
_CLI_SETTINGS = ("cli", "api_base_url", "api_key_source", "model", "reviewer_models",
                 "response_model_prefix", "response_model_prefixes", "reviewer_api_key_env")
# 私有配置不能将任意宿主变量转发到其他网关或席位。
_REVIEWER_KEYS = {("https://ppaibb.space/v1", "gemini-4-neon"): "GEMINI_API_KEY"}


def model_id(value):
    """严格路由与可持久化的网关响应字段只接受明确 ID。"""
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/+-]{0,191}", value) is not None


def response_prefix(config):
    """按本次请求的完整模型 ID 查找前缀，不从网关响应推断。"""
    if "response_model_prefixes" in config:
        return config["response_model_prefixes"].get(config["model"], "")
    return config.get("response_model_prefix", "")


def expected_model(config):
    model = config.get("model")
    return response_prefix(config) + model if model else None


def _set_response_prefixes(settings, data, key):
    reviewers = settings.get("reviewer_models", [])
    models = {settings["model"], *reviewers}
    if "response_model_prefixes" in data:
        prefixes = data["response_model_prefixes"]
        if ("response_model_prefix" in data or not isinstance(prefixes, dict)
                or not prefixes or not prefixes.keys() <= models):
            raise ValueError("response_model_prefixes 只接受已配置模型的前缀映射，不能同时指定 response_model_prefix")
        settings["response_model_prefixes"] = prefixes
    elif "response_model_prefix" in data:
        settings["response_model_prefix"] = data["response_model_prefix"]
        prefixes = dict.fromkeys(models, data["response_model_prefix"])
    else:
        return
    for model, prefix in prefixes.items():
        if (not isinstance(prefix, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,32}[./:]", prefix)
                or (key is not None and key in prefix + model) or not model_id(prefix + model)):
            raise ValueError("模型响应前缀须为受信任网关的固定命名空间，末尾用点、斜线或冒号")
    identities = {(prefixes.get(model, "") + model).casefold() for model in reviewers}
    if len(identities) != len(reviewers):
        raise ValueError("评审席位的预期响应 ID 不得重复")


def reviewer_pair(names):
    """两项配置必须是 GPT 和 Gemini。三项配置也支持原有的任意三席。"""
    if (not isinstance(names, list) or len(names) not in (2, 3) or not all(map(model_id, names))
            or len({name.casefold() for name in names}) != len(names)):
        raise ValueError("reviewer_models 须指定 GPT 和 Gemini 两个模型，或三个不同的模型 ID")
    gpt = [m for m in names if re.match(r"^(?:openai[./])?gpt-", m, re.I)]
    gemini = [m for m in names if re.match(r"^(?:google[./])?gemini-", m, re.I)]
    if gpt and len(gemini) == 1:
        return {"gpt": gpt[0], "gemini": gemini[0]}
    if len(names) == 2:
        raise ValueError("两项 reviewer_models 必须分别为 GPT 和 Gemini")
    return None


def _check_key(key):
    if (not isinstance(key, str) or len(key) > 8192
            or not re.fullmatch(r"[A-Za-z0-9._~+/-]+=*", key)):
        raise ValueError("请检查 API Key，要求非空的 Bearer Token")
    return key


def _reviewer_key(name):
    """仅在获准的评审绑定下读取个人凭据。显式设置的环境变量优先。"""
    value = os.getenv(name)
    if value is not None:
        return _check_key(value)
    if name != "GEMINI_API_KEY":
        raise ValueError("未设置评审模型密钥环境变量 " + name)
    return _personal_key("gemini-api-key", "GEMINI_API_KEY")


def _personal_key(filename, label):
    """路径由框架固定，私有配置仅能选择获准的凭据来源。"""
    error = (f"未设置 {label}，请检查 ~/.config/auto-chip/{filename} "
             "是否为本人所有的独立单行密钥文件，权限为 0600 或 0400")
    try:
        path = Path.home() / ".config/auto-chip" / filename
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid()
                    or stat.S_IMODE(info.st_mode) not in (0o400, 0o600)):
                raise ValueError(error)
            # 最长 8192 字节，允许一个 LF 或 CRLF。多读一字节以拒绝超长内容。
            value = stream.read(8195).decode("ascii")
    except (OSError, RuntimeError, UnicodeError):
        raise ValueError(error) from None
    return _check_key(re.sub(r"\r?\n\Z", "", value))


def _unique_fields(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("重复字段")
    return result


def _read_cli(block):
    """从同一个文件描述符核对权限并取出成对的网关、凭据。缺省模板不启用。"""
    from capabilities import config_yaml
    path = config_yaml.config_path(Path(block) / "config", "cli")
    label = "config/" + path.name
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 65536:
                raise ValueError(f"{label} 须是独立的普通文件，大小不超过 64 KiB")
            try:
                raw = stream.read(65537)
                if len(raw) > 65536:
                    raise ValueError
                text = raw.decode("utf-8-sig")
                if path.suffix == ".json":
                    data = json.loads(text, object_pairs_hook=_unique_fields)
                else:
                    data = config_yaml.loads(text)
            except (ValueError, RecursionError):
                # 解析器的异常可能包含整行凭据，不能写入错误输出或运行记录。
                raise ValueError(f"{label} 格式错误或字段重复，请检查 UTF-8 配置") from None
    except FileNotFoundError:
        return None, None
    except OSError:
        raise ValueError(f"无法安全读取 {label}，请检查文件权限及链接") from None

    if not isinstance(data, dict) or set(data) - {*_CLI_SETTINGS, "api_key"}:
        raise ValueError(f"{label} 只接受 api_key 和 " + "、".join(_CLI_SETTINGS))
    if data.get("cli") != "codex":
        raise ValueError(f"{label} 的 cli 目前仅支持 codex")
    if data == {"cli": "codex", "api_base_url": None, "api_key": None, "model": None}:
        return None, None
    if info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError(f"{label} 应归当前用户所有，请设置权限为 0600")
    url = base_url(data.get("api_base_url"))
    model = data.get("model")
    if model is None:
        model = DEFAULT_CODEX_MODEL
    if (not isinstance(model, str) or not model or model.startswith("-")
            or not model.isprintable() or any(c.isspace() for c in model)):
        raise ValueError(f"{label} 中的 model 须为有效的模型 ID，或使用 null")
    settings = {"cli": data["cli"], "api_base_url": url, "model": model}
    if "reviewer_models" in data:
        reviewer_pair(data["reviewer_models"])
        settings["reviewer_models"] = data["reviewer_models"]
    if "reviewer_api_key_env" in data:
        names = data["reviewer_api_key_env"]
        if (not isinstance(names, dict) or not names or any(
                mid not in settings.get("reviewer_models", []) or not isinstance(name, str)
                or _REVIEWER_KEYS.get((url, mid)) != name for mid, name in names.items())):
            raise ValueError("reviewer_api_key_env 的网关、评审模型或凭据变量未获授权")
        settings["reviewer_api_key_env"] = names
    if "api_key_source" in data:
        # 只允许个人 GPT 密钥发往指定网关的 OpenAI 模型。其他评审须独立绑定。
        dedicated = settings.get("reviewer_api_key_env", {})
        ordinary = [model, *(m for m in settings.get("reviewer_models", []) if m not in dedicated)]
        if (data["api_key_source"] != "ppaibb_personal" or data.get("api_key") is not None
                or url != "https://ppaibb.space/v1"
                or any(not model_id(m) or not m.startswith("openai.") for m in ordinary)):
            raise ValueError("api_key_source 只允许 ppaibb_personal 与匹配的 GPT 路由，不能同时填写 api_key")
        settings["api_key_source"] = data["api_key_source"]
        key = None
    else:
        key = _check_key(data.get("api_key"))
    _set_response_prefixes(settings, data, key)
    if key is not None and (key in url or key in model or any(key in mid for mid in settings.get("reviewer_models", []))):
        raise ValueError(f"请核对 {label} 的字段，密钥只应出现在 api_key")
    return settings, key


def apply_cli_config(block, agents):
    """用户配置只选择内置启动器，不允许指定可执行路径或附加参数。"""
    if agents.get("auth_mode") == "config" or "cli" in agents or "reviewer_models" in agents:
        raise ValueError("请在 config/cli.yaml 中配置 CLI，agents.yaml 保留部署参数")
    settings, _ = _read_cli(block)
    if settings is not None:
        # 仅在宿主读取指定的凭据，不授权挂载其他认证文件。
        agents.update(settings, auth_mode="config", auth_file=None, api_key_env=None,
                      codex_binary="codex", allow_secret_mount=False)
    validate_config(agents)


def base_url(value):
    """与 aicli 的 Codex 路由一致，比较包含路径的完整 HTTPS 地址。"""
    error = "API 地址必须是无用户信息、查询参数和片段的 HTTPS 网关地址"
    if not isinstance(value, str) or re.search(r'[\s\x00-\x1f\x7f\\?#"]', value):
        raise ValueError(error)
    try:
        parsed = urlsplit(value)
        valid = (parsed.scheme == "https" and parsed.hostname and parsed.port != 0
                 and parsed.username is None and not parsed.netloc.endswith(":"))
    except ValueError:
        raise ValueError(error) from None
    if not valid or not value.isprintable():
        raise ValueError(error)
    root = value.rstrip("/")
    return root if root.endswith("/v1") else root + "/v1"


def validate_config(config):
    """仅校验可持久化配置。未配置认证的初始模板仍可被读取。"""
    mode = config.get("auth_mode", "auth_file")
    url, name = config.get("api_base_url"), config.get("api_key_env")
    if "reviewer_models" in config:
        if mode != "config":
            raise ValueError("reviewer_models 只允许在 config/cli.yaml 中配置")
        reviewer_pair(config["reviewer_models"])
    if mode == "config":
        if (config.get("cli") != "codex" or config.get("auth_file") is not None
                or name is not None or config.get("codex_binary") != "codex"):
            raise ValueError("config/cli.yaml 的启动配置不一致")
        base_url(url)
        return
    if mode == "auth_file":
        if url is not None or name is not None:
            raise ValueError("auth_file 模式不能同时指定 api_base_url 或 api_key_env")
        return
    if mode not in ("api_key", "aicli") or config.get("auth_file") is not None:
        raise ValueError("请选择一种认证模式，API Key 和 aicli 模式须清空 auth_file")
    if mode == "aicli" and (name is not None or url is None):
        raise ValueError("aicli 模式须指定 api_base_url 并清空 api_key_env")
    endpoint = base_url(url) if url is not None else OPENAI_BASE_URL
    if name is not None and not re.fullmatch(r"(OPENAI|CODEX|HARNESS(?:_[A-Z0-9]+)*)_API_KEY", name):
        raise ValueError("请指定专用密钥变量，如 HARNESS_API_KEY")
    if endpoint != OPENAI_BASE_URL and name in ("OPENAI_API_KEY", "CODEX_API_KEY"):
        raise ValueError("自定义网关须使用 HARNESS_API_KEY 或 HARNESS_*_API_KEY 专用变量")


def _launcher_settings():
    """只解析 aicli init 的数据区块。不执行 shell，也不读取 Claude 配置。"""
    path = Path.home() / ".cshrc"
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise ValueError("aicli 配置须为普通文件")
            lines = stream.read().decode("utf-8", errors="surrogateescape").splitlines()
    except FileNotFoundError:
        return None
    except OSError:
        raise ValueError("无法安全读取 ~/.cshrc 中的 aicli 配置") from None
    start, end = "# >>> ppaibb-claude init >>>", "# <<< ppaibb-claude init <<<"
    if start not in lines and end not in lines:
        return None
    if info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("含 aicli 凭据的 ~/.cshrc 须归当前用户所有且仅本人可读写")
    error = "aicli 配置区块无效或重复，请重新运行 aicli init"
    if lines.count(start) != 1 or lines.count(end) != 1 or lines.index(start) >= lines.index(end):
        raise ValueError(error)
    values = {}
    for line in lines[lines.index(start) + 1:lines.index(end)]:
        if line.startswith("setenv ANTHROPIC_"):
            match = re.fullmatch(r"setenv ANTHROPIC_(BASE_URL|AUTH_TOKEN|API_KEY) '([^']+)'", line)
            if not match or match[1] in values:
                raise ValueError(error)
            values[match[1]] = match[2]
    return values


def _launcher_key(expected):
    values = _launcher_settings()
    if values is None:
        values = {key: os.getenv("ANTHROPIC_" + key) for key in ("BASE_URL", "AUTH_TOKEN", "API_KEY")}
    keys = [values.get(k) for k in ("AUTH_TOKEN", "API_KEY") if values.get(k)]
    if not values.get("BASE_URL") or len(keys) != 1:
        raise ValueError("请运行 aicli init，或同时提供 ANTHROPIC_BASE_URL 和唯一的 Token 或 API Key")
    if base_url(values["BASE_URL"]) != base_url(expected):
        raise ValueError("aicli 网关与 api_base_url 不匹配，拒绝转发凭据")
    return keys[0]


def credential(config, *, block=None, reviewer_model=None):
    """仅向 Agent 作业提供一次性输入。绝不修改传入的基线配置。"""
    validate_config(config)
    if config.get("auth_mode") == "config":
        if block is None:
            raise ValueError("读取 config/cli.yaml 需要 Block 路径")
        settings, key = _read_cli(block)
        if not settings or any(config.get(k) != settings.get(k) for k in _CLI_SETTINGS):
            raise ValueError("CLI、网关或模型与当前基线不匹配，请检查 config/cli.yaml")
        if reviewer_model is not None:
            if reviewer_model not in settings.get("reviewer_models", []):
                raise ValueError("所选评审模型不在当前基线中")
            name = settings.get("reviewer_api_key_env", {}).get(reviewer_model)
            if name:
                return _reviewer_key(name)
        if settings.get("api_key_source") == "ppaibb_personal":
            return _personal_key("ppaibb-api-key", "ppaibb_personal")
        return key
    if not config.get("allow_secret_mount"):
        raise ValueError("尚未授权 Agent 使用凭据，请核对 allow_secret_mount")
    mode = config.get("auth_mode", "auth_file")
    if mode == "auth_file":
        if not config.get("auth_file"):
            raise ValueError("尚未配置专用 Codex 认证文件 auth_file")
        return None
    if mode == "aicli":
        key = _launcher_key(config["api_base_url"])
    else:
        official = base_url(config.get("api_base_url") or OPENAI_BASE_URL) == OPENAI_BASE_URL
        name = config.get("api_key_env") or ("OPENAI_API_KEY" if official else "HARNESS_API_KEY")
        key = os.getenv(name)
        if not key:
            raise ValueError("未设置 Agent 密钥环境变量 " + name)
    return _check_key(key)
