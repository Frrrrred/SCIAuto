# 工程记忆检索权重

此目录固定 BAAI/bge-small-zh-v1.5 的 Xenova ONNX 量化版及其分词器。模型与分词器各自的固定来源、长度及 SHA-256 见 [source.json](source.json)。模型卡声明 MIT 许可证。[原始模型](https://huggingface.co/BAAI/bge-small-zh-v1.5) · [ONNX 版本](https://huggingface.co/Xenova/bge-small-zh-v1.5/tree/75c43b069aac4d136ba6bc1122f995fedcfd2781)

SCIAuto 使用本机科研 Docker 镜像提供 ONNX Runtime CPU 与 tokenizers。每次查询的临时容器通过标准输入读取所选工程已授权的候选文本。模型文件与推理程序以只读方式挂载，运行期关闭容器网络。读取记忆目录及按原文匹配可独立于该镜像工作。

