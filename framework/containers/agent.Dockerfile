# 部署者必须提供已审查、包含 Python 3 的 Linux 基础镜像及其摘要。
# 构建上下文中放置匹配目标架构的 Linux Codex CLI 二进制，禁止放认证文件。
ARG BASE_IMAGE
FROM ${BASE_IMAGE}
COPY --chmod=0755 codex /usr/local/bin/codex
WORKDIR /work
# 运行 UID、只读根文件系统、网络、资源及挂载由 agent_runner.py 内置隔离管理固定设置。
