# rag-kb 提交 GitHub 操作指南

> 适用目录：`C:\Users\Lenovo\PycharmProjects\rag-kb\rag-kb\`
> 目标仓库：https://github.com/qianshus/rag-kb.git

---

## 一、当前诊断

执行过 `git ls-files` 后，发现仓库里有三处不该提交的内容：

| 问题 | 具体文件 | 后果 |
|---|---|---|
| 密码文件被跟踪 | `.env.admin_credentials` | 推上去等于公开后台管理员密码 |
| 模型权重被跟踪 | `scripts/data/models/hub/models--BAAI--bge-m3/.../pytorch_model.bin`、`model.safetensors` | 单文件远超 GitHub 的 100MB 上限，push 必然被拒 |
| 忽略规则没生效 | `.gitignore` 里的 `data/models/*` | 它只匹配仓库根目录，管不到 `scripts/data/models/`，缓存被漏放进来 |

**结论：还没推上去。** 因为 GitHub 对超过 100MB 的文件一律拒收，而 `pytorch_model.bin` 约 2.2GB，所以这个 commit 不可能推送成功。

---

## 二、为什么只改 .gitignore 不够

`.gitignore` 只对「尚未被跟踪」的文件生效。上面那两个文件**已经写进 `Initial commit` 了**，
即使现在补上规则，它们依然在版本历史里，`git push` 照样会把它们发出去。

所以必须**重建本地仓库**。好消息是本地只有 1 个 commit、且从未推送，重建零损失。

---

## 三、三步修复

### 第 0 步：确认远程仓库确实是空的

在项目目录打开 PowerShell：

```powershell
cd C:\Users\Lenovo\PycharmProjects\rag-kb\rag-kb
git ls-remote --heads origin
```

- **没有任何输出** → 远程是空的，继续往下做。
- **输出里有 `refs/heads/main`** → 远程已经有内容，先去 GitHub 网页把这个仓库**删掉**重建一个空仓库，再继续。

### 第 1 步：替换 .gitignore 与 README 同级文件

把本次交付的 `.gitignore` 覆盖到项目根目录（和 `run.py`、`app\` 同级），
`LICENSE` 也一并放进去。

### 第 2 步：重建仓库并重新提交

```powershell
# 删掉旧的版本历史（只删 .git，不动任何代码和数据）
Remove-Item -Recurse -Force .git

# 重新初始化
git init
git add .

# 关键一步：提交前核对列表
git status --short
```

执行 `git status --short` 后，**必须确认下面三类内容一个都不出现**：

- `.env` 开头的任何文件（`.env`、`.env.secret`、`.env.admin_credentials`）
- `scripts/data/` 开头的任何路径
- `.bin` / `.safetensors` / `pytorch_model.bin` 等模型文件

确认干净后再提交：

```powershell
git commit -m "feat: 基于RAG的大模型知识库系统（混合检索+引用溯源+拒答）"
git remote add origin https://github.com/qianshus/rag-kb.git
git branch -M main
git push -u origin main
```

### 第 3 步：推送后核对

打开 https://github.com/qianshus/rag-kb ，确认：

- 仓库里**没有** `.env.admin_credentials`
- 仓库大小正常（应为几 MB 级别，不是 GB 级）
- `README.md`、`app/`、`scripts/`、`static/`、`templates/` 都在

---

## 四、如果 `git ls-remote` 显示远程已有 main 分支

说明之前可能推成功过（概率很低，因为大文件一定被拒），此时按下面处理：

1. 先去 GitHub 仓库的 **Settings → 最下方 Danger Zone → Delete this repository**，把仓库删掉。
2. 重新 `New repository`，名字仍用 `rag-kb`，**不要勾选** Add README / .gitignore / license。
3. 再回到第 2 步重建本地仓库、重新推送。
4. 同时把后台管理员密码改掉（`admin` 账号密码在 `.env.admin_credentials` 里）。

---

## 五、推送时要求登录怎么办

GitHub 已经不支持用账号密码推送。密码那一栏要填 **Personal Access Token**：

1. GitHub 网页 → 右上角头像 → **Settings**
2. 左侧最下 → **Developer settings** → **Personal access tokens** → **Tokens (classic)**
3. **Generate new token (classic)**，勾选 `repo` 权限，生成后复制
4. 回到 PowerShell，账号填 GitHub 用户名，密码栏粘贴这个 token

---

## 六、提交前自查清单

| 检查项 | 期望结果 |
|---|---|
| `git status --short` 里有无 `.env*` | 无 |
| 有无 `scripts/data/` | 无 |
| 有无 `*.bin` / `*.safetensors` | 无 |
| 有无个人简历 docx | 无（已加进 .gitignore） |
| `git count-objects -vH` 的 size-pack | 几 MB 以内，不是 GB |
| GitHub 网页仓库大小 | 正常 |

---

## 七、后续日常更新

改完代码只需要三条命令：

```powershell
git add .
git commit -m "feat: 这里写你改了什么"
git push
```
