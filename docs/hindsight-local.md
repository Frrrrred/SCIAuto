# 构建与启用本机 Hindsight

Windows r8 安装助手和「设置 → 环境管理 → Docker → 从零构建镜像」共用一个向导。选中「同时构建 Hindsight 记忆镜像」会生成 `local/sciauto-hindsight:1.1.0`。默认不开启记忆，构建完成后不会启动服务、复用别人的存储卷或迁移已有 Bank。已在使用本地服务的用户可以跳过此步骤。全量重建需要联网和额外的磁盘空间。

## 镜像包含的内容

构建使用与工作台相同的固定摘要 Python 基础镜像。安装包提供配方，本机下载和安装以下组件。

- [Hindsight API 1.1.0](https://pypi.org/project/hindsight-api-slim/1.1.0/) 与 [pg0-embedded](https://pypi.org/project/pg0-embedded/0.18.1/) 提供 API 和本地数据库。
- [Hindsight Control Plane](https://www.npmjs.com/package/@vectorize-io/hindsight-control-plane/v/1.1.0) 提供原生可视化界面。
- [BGE Small](https://huggingface.co/BAAI/bge-small-en-v1.5) 与 [MiniLM](https://huggingface.co/cross-encoder/ms-marco-MiniLM-L-6-v2) 用于本地 CPU 向量化和重排。配方锁定模型版本和权重摘要。模型主要面向英语，中文语料应另外评估检索质量。

保留本机部署的回环端口、独立数据库卷、1 GiB 共享内存和单并发设置。发布包不包含账户、登录目录、个人模型绑定、现有记忆或访问密钥。生成式模型默认关闭。需要生成、抽取和反思时，由用户独立选择可用模型并核对数据去向，详见 [Hindsight 服务说明](https://hindsight.vectorize.io/1.1/developer/services)。健康检查通过仅说明服务可用。

## 启动独立实例

先确认 8888 和 9999 未被占用。如已有同名容器、同名卷或正在使用的服务，请先检查用途并保留备份。以下示例面向新安装，使用独立容器与卷，不会拉取应用镜像。

```powershell
docker run --detach --pull=never --name sciauto-hindsight-local --restart=no --shm-size=1g `
  --publish 127.0.0.1:8888:8888 --publish 127.0.0.1:9999:9999 `
  --env HINDSIGHT_API_LLM_MAX_CONCURRENT=1 --env HINDSIGHT_API_WORKER_ID=sciauto-local `
  --volume sciauto-hindsight-local-data:/home/hindsight/.pg0 local/sciauto-hindsight:1.1.0
docker inspect --format '{{.State.Health.Status}}' sciauto-hindsight-local
```

首次启动要初始化数据库和模型。等容器状态为 `healthy`，检查 [API 就绪状态](http://127.0.0.1:8888/health/ready) 和 [本机控制台](http://127.0.0.1:9999/)。再在「研究记忆」中确认本机服务地址、Bank 与使用范围后按需启用。工作台使用宿主桥接访问回环服务。不要把服务暴露到公网上。

停止时使用 `docker stop sciauto-hindsight-local`，恢复时使用 `docker start sciauto-hindsight-local`。升级前先检查版本和卷备份。重建镜像不会改变正在运行的容器，保留旧容器和原卷可供回退。不要让两个实例同时写入同一数据库目录。

源码用户也可以从仓库根目录执行 `docker compose --profile memory build --no-cache sciauto-hindsight`，然后执行 `docker compose --profile memory up -d --no-build --pull never sciauto-hindsight`。此方式使用独立的 Compose 卷，和上面的单容器启动方式任选其一。
