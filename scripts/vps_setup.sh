#!/bin/bash
exec > ~/filingdiff_setup.log 2>&1
set -x
cd ~/filingdiff
python3 -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements.txt
echo "PIP_DONE"
cd ~
NODE_VER=v22.12.0
if [ ! -d node-v$NODE_VER-linux-x64 ]; then
  curl -sL https://nodejs.org/dist/$NODE_VER/node-v$NODE_VER-linux-x64.tar.xz -o node.tar.xz && tar -xJf node.tar.xz
fi
~/node-v$NODE_VER-linux-x64/bin/node --version
echo "NODE_DONE"
