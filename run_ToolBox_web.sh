#!/usr/bin/env bash
set -eu
# 在启动 Python 服务的同时，等待 2 秒后打开浏览器
(
  sleep 2
  open http://127.0.0.1:5000
) &

exec ~/miniforge3/bin/mamba run -n space python app.py
