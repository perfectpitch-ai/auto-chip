"""宿主机认证适配。配置和凭据分别处理，密钥只在派发时取用。"""
import os
from pathlib import Path
import re
import stat
from urllib.parse import urlsplit

OPENAI_BASE_URL = "https://api.openai.com/v1"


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


def credential(config):
    """仅向 Agent 作业提供一次性输入。绝不修改传入的基线配置。"""
    validate_config(config)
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
    if len(key) > 8192 or not re.fullmatch(r"[A-Za-z0-9._~+/-]+=*", key):
        raise ValueError("Agent 凭据不是有效的 Bearer Token")
    return key
