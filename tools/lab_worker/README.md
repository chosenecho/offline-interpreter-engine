# 私有算力机 CPU 回放

从引擎仓库根目录用 PowerShell 操作已有的 pc-gpu 节点。先检查 pc status 和 pc jobs。游戏优先，正在运行的作业不会在游戏启动时自动退出。只用生成的两段 SAPI 示例，保持 out/fixtures 下同名文件为合成样本。不要把个人录音、密钥或私有报告放在同步的源码目录中。

## 日常运行

~~~powershell
python tools/lab_worker/deploy.py --baseline --replay
python tools/lab_worker/deploy.py --replay
~~~

第一条复用固定版本，第二条上传工作树的宿主源码、增量构建并回放。按需选择一条。仅更新脚本时用 --sync-only，C++ 有改动时必须重新构建。无参数会同步并编译。脚本返回 pc 作业号，使用 pc state ID、pc logs ID 查看执行结果，进入 out/lab_worker 后用 pc fetch ID 取回环境、两个 metrics.json 和 scores.json。提交成功不代表执行通过。默认按原速输入并启用中文合成，按仓库默认门槛和 --gate-require-speech 评分。

工作目录 /opt/interpreter-lab 包含 baseline、build、current、build-current、llama、runtime、models 和 fixtures。current 指向最近发布的源码快照，只有对应编译作业成功才可以把 build-current 的结果归于此版本。脚本会传送 Git 已跟踪的宿主源码和 tools/lab、lab_worker、lab_ui、lab_device、lab_gpu、lab_suite 目录支持的脚本及静态资源。同步任务在 pc 队列中串行发布。保留每轮快照与报告，按项目自行管理磁盘用量。

## 空目录初始化

下例从相邻的耳边译应用仓库读取锁定提交。目录布局不同时调整锁文件路径。工作节点上已安装的 baseline 保持初始化时的版本，更新应用锁文件不会自动更新它。

需要本机 WSL 的干净、浅克隆、detached HEAD 的 llama.cpp 缓存及 Linux x86_64 CPU 版 libonnxruntime.so 1.22.1。只对新的独立目录执行。模型缓存和示例的准备方法见仓库 README。

~~~powershell
New-Item -ItemType Directory -Force out/lab_worker
$revision = (Get-Content ../offline-interpreter/engine.lock.json -Raw | ConvertFrom-Json).revision
if ($revision -notmatch '^[0-9a-f]{40}$') { throw 'Invalid engine revision' }
git archive --format=tar -o out/lab_worker/oi-baseline.tar $revision
if ($LASTEXITCODE) { throw 'Pinned engine commit unavailable' }
wsl -e bash -ec 'dest="$PWD/out/lab_worker"; cd ~/.cache/offline-interpreter-alpha; tar -chf "$dest/oi-deps.tar" llama/.git/objects llama/.git/HEAD llama/.git/shallow llama/.git/refs runtime/libonnxruntime.so'
scp out/lab_worker/oi-deps.tar out/lab_worker/oi-baseline.tar pc-gpu:D:/Compute/work/
pc run 'set -e; mkdir /opt/interpreter-lab; cd /opt/interpreter-lab; mkdir baseline; tar -xf /mnt/d/Compute/work/oi-deps.tar; git -C llama init; git -C llama checkout --detach 0a59041a37667478c8dd35f5b37ed264455372ef; tar -xf /mnt/d/Compute/work/oi-baseline.tar -C baseline; cmake -S baseline -B build -DCMAKE_BUILD_TYPE=Release -DLLAMA_CPP_DIR=/opt/interpreter-lab/llama -DOFFLINE_AI_BUILD_TESTS=ON -DOFFLINE_AI_BUILD_CLI=ON; cmake --build build --parallel 6 --target interpreter_probe'
~~~

确认编译作业退出码为 0 后，执行 python tools/lab_worker/deploy.py --inputs --baseline --replay。该命令只上传清单中的主模型及两段示例，并在节点上校验模型。上传完成后若要重新从暂存目录复制，可以用 --stage 替代 --inputs。默认命令不会重复上传模型。
