# 商业 EDA 环境和许可证不能由通用脚本猜测或重新分发。
# EDA_BASE_IMAGE 应是部署者已安装好 EDA、Python 3 和项目适配器的镜像。
ARG EDA_BASE_IMAGE
FROM ${EDA_BASE_IMAGE}
WORKDIR /work
# 工具入口在运行时只读挂载；不复制原始工程、认证或许可证到本层。
