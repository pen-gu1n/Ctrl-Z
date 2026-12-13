#!/bin/bash
# シミュレーション（Gazebo + MoveIt 2 + CRANE-X7）に必要なパッケージを入れる。sudo で実行する。
#   sudo bash ~/ctrlz_ws/src/Ctrl-Z/syogi_ros2/scripts/install_sim_deps.sh
set -e
cd "$(dirname "$0")/../../.."   # ワークスペースの src（~/ctrlz_ws/src）
source /opt/ros/jazzy/setup.bash
apt-get update
[ -f /etc/ros/rosdep/sources.list.d/20-default.list ] || rosdep init
rosdep update   # root で rosdep install するので、root 用のキャッシュを作る
rosdep install --from-paths . --ignore-src -y -r --rosdistro jazzy
echo "完了しました"
