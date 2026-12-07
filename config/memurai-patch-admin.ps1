# ============================================================
# 以管理员身份运行：把 Memurai 配置持久化（AOF + 内存上限 + LRU）
# ============================================================
$conf = 'C:\Program Files\Memurai\memurai.conf'

# 1) 开启 AOF 持久化（把已有的 appendonly no 改为 yes）
(Get-Content $conf) -replace '^appendonly no\s*$', 'appendonly yes' | Set-Content $conf

# 2) 追加内存与淘汰策略（文件末尾追加，Redis 以最后出现的值为准）
@(
  '',
  '# --- 项目一聊天室配置（追加）---',
  'appendonly yes',
  'appendfsync everysec',
  'maxmemory 256mb',
  'maxmemory-policy allkeys-lru'
) | Add-Content $conf

Write-Host '配置已写入。正在重启 Memurai 服务...' -ForegroundColor Green
Restart-Service -Name Memurai -Force
Start-Sleep -Seconds 2

# 3) 验证
& 'C:\Program Files\Memurai\memurai-cli.exe' config get appendonly
& 'C:\Program Files\Memurai\memurai-cli.exe' config get maxmemory
& 'C:\Program Files\Memurai\memurai-cli.exe' config get maxmemory-policy
& 'C:\Program Files\Memurai\memurai-cli.exe' ping
