-- 事项：doc 是命令行推上来的整份 JSON；updated 是服务器收到的时刻（秒）
CREATE TABLE IF NOT EXISTS items (id TEXT PRIMARY KEY, doc TEXT NOT NULL, updated INTEGER NOT NULL);
-- 回话：一件事只留他最新的一次（历史在本机文件里）；ts 是服务器时刻（秒）
CREATE TABLE IF NOT EXISTS answers (id TEXT PRIMARY KEY, choice TEXT, note TEXT NOT NULL DEFAULT '', ts INTEGER NOT NULL);
