# VPS 部署指南（与 legacy em-celery 一致）

- 运行用户：**Admin**
- 配置文件：**`~/.em_celery/config.ini`**
- 日志目录：**`~/.em_celery/logs`**
- 代码目录：**`/home/Admin/em-spapi-celery`**
- systemd：**catalog / offer 两个 worker，只消费、不发送**

## 目录布局

```
/home/Admin/em-spapi-celery/     # 应用代码 + .venv
/home/Admin/.em_celery/
  config.ini                    # SP-API、ES（broker 用 BROKER_URL 环境变量）
  logs/                         # CLI 文件日志（可选）
  data/                         # 运行时数据
/etc/conf.d/em_celery           # systemd EnvironmentFile（与 legacy 一致）
```

## 监听哪些 Redis 队列

**推荐：在 `/etc/conf.d/em_celery` 配置**（每次 worker 启动时读取）：

```ini
CELERY_CATALOG_QUEUES=SpapiCatalogItemsUpdate_US,SpapiCatalogItemsUpdate_UK
CELERY_CATALOG_CONCURRENCY=2

CELERY_OFFER_QUEUES=SpapiItemOffersUpdate_US,SpapiItemOffersUpdate_UK,SpapiSingleItemOfferUpdate_US,SpapiSingleItemOfferUpdate_UK
CELERY_OFFER_CONCURRENCY=1
```

> offer task 的 `rate_limit='6/m'` 是**每进程** 0.1 req/s，所以并发 4 会变成 0.4 req/s，容易触 429。`deploy/conf.d/em_celery.example` 用 `1`；要调高请先看 `docs/SPAPI_RATE_LIMITING.md`。

也支持 legacy 合并写法（会按队列名前缀自动拆分）：

```ini
CELERY_QUEUES=SpapiCatalogItemsUpdate_US,SpapiItemOffersUpdate_US,SpapiCatalogItemsUpdate_UK,SpapiItemOffersUpdate_UK,SpapiSingleItemOfferUpdate_US,SpapiSingleItemOfferUpdate_UK
CELERY_CONCURRENCY=2
```

改完后重启对应 worker 即可。

```bash
sudo systemctl restart em-spapi-celery-catalog-worker em-spapi-celery-offer-worker
```

## 挂到旧队列

1. `BROKER_URL` 在 `/etc/conf.d/em_celery`（systemd EnvironmentFile）
2. 队列名写在 `/etc/conf.d/em_celery`（见上）

Sender 继续用旧机器上的 em-celery 工具发任务。

## 安装

代码用 **git** 管理在 `/home/Admin/em-spapi-celery`；`install.sh` 只装依赖和 systemd，**不再 rsync**。

```bash
# 需已存在 Admin 用户（install.sh 会自动安装 uv）
sudo -u Admin git clone <repo-url> /home/Admin/em-spapi-celery
sudo /home/Admin/em-spapi-celery/deploy/install.sh

sudo -u Admin nano /home/Admin/.em_celery/config.ini
sudo nano /etc/conf.d/em_celery
sudo systemctl enable --now em-spapi-celery-catalog-worker em-spapi-celery-offer-worker
```

## systemd 服务

| 单元 | 队列来源 |
|------|----------|
| `em-spapi-celery-catalog-worker` | `CELERY_CATALOG_QUEUES`（或拆分后的 `CELERY_QUEUES`） |
| `em-spapi-celery-offer-worker` | `CELERY_OFFER_QUEUES`（或拆分后的 `CELERY_QUEUES`） |

```bash
systemctl status em-spapi-celery-catalog-worker em-spapi-celery-offer-worker
journalctl -u em-spapi-celery-catalog-worker -f
journalctl -u em-spapi-celery-offer-worker -f
```

改 `config.ini` 后重启对应服务。

## 配置

**config.ini**：固定路径 `~/.em_celery/config.ini`（Admin 用户 home 下）

**EnvironmentFile**：`/etc/conf.d/em_celery`（`BROKER_URL`、队列、并发等）

## 单机手动升级

```bash
cd /home/Admin/em-spapi-celery
sudo -u Admin git pull
sudo -u Admin uv sync --no-dev
sudo systemctl restart em-spapi-celery-catalog-worker em-spapi-celery-offer-worker
```

## 批量升级（Ansible）

在操作者自己的机器上、仓库根目录执行。playbook 只部署 `origin/main`，代码要先合并并 push。

**前提**

- 能访问内部 Google Drive 运维文件夹，下载其中的 `spapi_vm_ips.tsv`
- 本机默认 SSH 私钥（例如 `~/.ssh/id_ed25519`）对应的公钥已加入各 VM 的 `Admin` 用户；如使用非默认 key，请在 `ansible/ansible.cfg` 设置 `private_key_file`，或通过 `-e ansible_ssh_private_key_file=/path/to/key` 覆盖
- VM 上的 `Admin` 有免密 sudo

**步骤**

```bash
# 1. 从 Drive 下载 spapi_vm_ips.tsv，放到 ansible/spapi_vm_ips.tsv（已被 git 忽略，勿提交）

# 2. 安装 Ansible，生成 inventory
uv tool install 'ansible-core>=2.17,<2.20'
python3 ansible/bin/build_inventory.py

# 3. 检查 SSH 和 sudo
export ANSIBLE_CONFIG=ansible/ansible.cfg
ansible -i ansible/inventory/hosts.ini spapi --limit c810us -b -m ping

# 4. 先更新一台，确认日志正常
ansible-playbook -i ansible/inventory/hosts.ini ansible/playbooks/deploy.yml --limit c810us

# 5. 再按区域扩大：na / eu / fe
ansible-playbook -i ansible/inventory/hosts.ini ansible/playbooks/deploy.yml --limit na
```

**注意**

- 不加 `--limit` 会更新全部主机，每批 5 台（`-e deploy_serial=1` 可改为逐台）。
- 会重启 catalog 和 offer 两个 worker，并把两个 unit 都设为 enabled，包括原本 disabled 或已停止的。
- VM 不在 `main` 分支或工作区有改动时会中止。
- 没有自动回滚；不更新 `config.ini`、`/etc/conf.d/em_celery` 和 systemd unit 文件。
- 新增 VM 时，除了更新 TSV，还要在 `ansible/bin/build_inventory.py` 的 `REGION` 中加上主机名。

## 安全提示

- 勿将 `config.ini` 提交 git
- 建议 `chmod 640 ~/.em_celery/config.ini`
