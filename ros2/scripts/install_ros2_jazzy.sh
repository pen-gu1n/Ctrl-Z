#!/usr/bin/env bash
# Ubuntu 24.04 に ROS 2 Jazzy（ros-base）と、このリポジトリのビルドに必要なものを入れる。
# 公式手順 https://docs.ros.org/en/jazzy/Installation/Ubuntu-Install-Debs.html に沿っている。
#   bash scripts/install_ros2_jazzy.sh      （途中で sudo のパスワードを聞かれます）
set -euo pipefail

. /etc/os-release
if [ "${VERSION_CODENAME}" != "noble" ]; then
  echo "このスクリプトは Ubuntu 24.04 (noble) 用です（この環境: ${PRETTY_NAME}）" >&2
  exit 1
fi

sudo apt-get update
sudo apt-get install -y software-properties-common curl
sudo add-apt-repository -y universe

# ROS 2 の apt リポジトリを登録する（ros2-apt-source パッケージ）
VER=$(curl -s https://api.github.com/repos/ros-infrastructure/ros-apt-source/releases/latest | grep -F '"tag_name"' | awk -F'"' '{print $4}')
curl -L -o /tmp/ros2-apt-source.deb \
  "https://github.com/ros-infrastructure/ros-apt-source/releases/download/${VER}/ros2-apt-source_${VER}.${VERSION_CODENAME}_all.deb"
sudo dpkg -i /tmp/ros2-apt-source.deb

sudo apt-get update
sudo apt-get install -y ros-jazzy-ros-base ros-dev-tools python3-numpy python3-pytest build-essential cmake

if [ ! -f /etc/ros/rosdep/sources.list.d/20-default.list ]; then
  sudo rosdep init
fi
rosdep update

echo
echo "完了しました。新しいターミナルで次を実行すると ROS 2 が使えます:"
echo "  source /opt/ros/jazzy/setup.bash"
