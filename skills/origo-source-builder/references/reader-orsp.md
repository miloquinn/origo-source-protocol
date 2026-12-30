# 开元阅读 · 元源接入

ORSP 是元源协议。拥有内容或服务端接口时选这一条路。已有传统规则的迁移先看 reader-rules 的迁移步骤。用公开 HTTPS，独立保管授权数据，客户端只接收稳定的发现地址。应用内助手只能指导搭建、分析脱敏数据和解释检查结果，不执行 Python，不把 ORSP 发现文档写成传统书源。

## 接入与排错

1. 新服务发布 /.well-known/origo-source.json，protocol 为 origo-source。为开元阅读 3.3.6 同时提供 /.well-known/open-reading-source.json，protocol 为 open-reading-source。两者必须指向相同 id、apiBaseUrl 和内容。优先把兼容发现地址交给该版用户导入。不要用 127.0.0.1 作为手机访问电脑的地址。
2. 检查 protocolVersion 为 1.x、稳定的 id、name、以斜杠结尾的 HTTP(S) apiBaseUrl，capabilities 含 search、detail、catalog、content。保留旧协议请求头兼容。当前工具对应 ORSP 1.6 候选版。
3. 用真实关键词验证 v1/search，沿返回的书籍 ID 读取 v1/books/{bookId}、v1/books/{bookId}/chapters 和 v1/books/{bookId}/chapters/{chapterId}。核对 ID、标题、目录顺序、分页与正文。若只拿到发现文档，明确标为静态检查。电脑包有生成器和 HTTP 探针，详见 https://xorigox.com/zh-CN/docs/source-building 。
4. 发现成功但无法阅读时，先检查地址可达性、协议标识、相对路径和实际响应。遇 401 或 403 时遵守授权范围；版本冲突 409 时丢弃旧分页并重新取得快照。报告失败环节、证据及下一步，勿回显正文或令牌。

## 可选能力

- 修订原章或调换排序时也要更新快照。验证同章数更新和旧目录版本冲突。
- 封面检查列表与详情一致、匿名 GET、图片类型与尺寸。不要传递私密请求头。
- 榜单保持同一榜单快照下的分页和名次。EPUB 核验文件大小与散列；图片和录音核对实际响应与过期刷新。
- 只声明服务实际实现并测过的能力。协议支持、服务实现和当前设备可用性分开说明。
