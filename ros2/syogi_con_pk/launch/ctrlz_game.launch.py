"""実機で対局するのに必要なノードを全部まとめて起動する。

  ros2 launch syogi_con_pk ctrlz_game.launch.py                 # 人間が先手・ロボットが後手（既定）
  ros2 launch syogi_con_pk ctrlz_game.launch.py robot:=sente    # ロボットが先手（盤の 99 がアームの手前）
  ros2 launch syogi_con_pk ctrlz_game.launch.py arm_port:=/dev/ttyUSB0 lift_port:=/dev/ttyUSB1

起動するもの:
  - CRANE-X7 の実機制御（crane_x7_control）
  - MoveIt（/compute_ik を使う）
  - 磁石リフト（magnet_lift）
  - カメラ + 盤面認識（d435.launch.py。robot:=gote なら rotate_180:=true）
  - 将棋 AI（shogi_engine）
  - 対局用アーム（ctrlz_arm --robot <robot>）。アームと MoveIt が立ち上がるのを待ってから起動する

対局画面はキーボード入力があるので、別のターミナルで起動する（人間が先手なら）:
  ros2 run shogi_engine play --vision --side sente

ポートを指定しなければ USB の ID から自動で探す（U2D2 = 0403:6014、近藤アダプター = 165c:0008）。
近藤アダプターは挿すたびに（sudo）次が必要:
  sudo modprobe ftdi_sio && echo 165c 0008 | sudo tee /sys/bus/usb-serial/drivers/ftdi_sio/new_id
電源を入れた直後はアームが「no status packet」で起動に失敗することがある。その時は起動し直す。
"""
import glob
import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import (DeclareLaunchArgument, IncludeLaunchDescription, LogInfo,
                            OpaqueFunction, TimerAction)
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node

U2D2_ID = ("0403", "6014")
KONDO_ID = ("165c", "0008")


def find_tty(vid, pid):
    """USB の VID:PID が一致する /dev/ttyUSB* を返す（なければ空文字）"""
    for dev in sorted(glob.glob("/dev/ttyUSB*")):
        path = os.path.realpath("/sys/class/tty/%s/device" % os.path.basename(dev))
        while path != "/" and not os.path.exists(os.path.join(path, "idVendor")):
            path = os.path.dirname(path)
        try:
            with open(os.path.join(path, "idVendor")) as f:
                v = f.read().strip()
            with open(os.path.join(path, "idProduct")) as f:
                p = f.read().strip()
        except OSError:
            continue
        if (v, p) == (vid, pid):
            return dev
    return ""


def launch_file(package, name):
    return PythonLaunchDescriptionSource(
        os.path.join(get_package_share_directory(package), "launch", name))


def setup(context):
    robot = LaunchConfiguration("robot").perform(context)
    if robot not in ("sente", "gote"):
        raise RuntimeError("robot は sente か gote にしてください（%r）" % robot)
    human = "gote" if robot == "sente" else "sente"
    rotate = "true" if robot == "gote" else "false"

    arm_port = LaunchConfiguration("arm_port").perform(context) or find_tty(*U2D2_ID)
    lift_port = LaunchConfiguration("lift_port").perform(context) or find_tty(*KONDO_ID)
    if not arm_port:
        raise RuntimeError("U2D2（アーム）が見つかりません。USB とアームの電源を確かめるか arm_port:= で指定してください")
    if not lift_port:
        raise RuntimeError("近藤のアダプター（磁石リフト）のポートがありません。挿してあるなら次を実行してください（sudo）: "
                           "sudo modprobe ftdi_sio && echo 165c 0008 | sudo tee /sys/bus/usb-serial/drivers/ftdi_sio/new_id")

    delay = float(LaunchConfiguration("arm_node_delay").perform(context))
    actions = [
        LogInfo(msg="ロボット = %s、アーム = %s、磁石リフト = %s、認識 rotate_180 = %s"
                % (robot, arm_port, lift_port, rotate)),
        IncludeLaunchDescription(
            launch_file("crane_x7_control", "crane_x7_control.launch.py"),
            launch_arguments={"port_name": arm_port}.items()),
        IncludeLaunchDescription(
            launch_file("crane_x7_moveit_config", "run_move_group.launch.py"),
            launch_arguments={"port_name": arm_port}.items()),
        IncludeLaunchDescription(
            launch_file("magnet_lift", "magnet_lift.launch.py"),
            launch_arguments={"port": lift_port}.items()),
        IncludeLaunchDescription(
            launch_file("shogi_board_recognizer_ros", "d435.launch.py"),
            launch_arguments={"rotate_180": rotate}.items()),
        IncludeLaunchDescription(
            launch_file("shogi_engine", "engine.launch.py"),
            launch_arguments={"default_time_ms": LaunchConfiguration("think_ms")}.items()),
        # ctrlz_arm は /compute_ik を待つが、コントローラーの準備は待たないので少し遅らせて起動する
        TimerAction(period=delay, actions=[
            Node(package="syogi_con_pk", executable="ctrlz_arm", name="ctrlz_arm", output="screen",
                 arguments=["--robot", robot]),
            LogInfo(msg="アームが撮影姿勢で止まったら、別のターミナルで（貼り付けず手で入力）: "
                        "ros2 run shogi_engine play --vision --side %s" % human),
        ]),
    ]
    return actions


def generate_launch_description():
    return LaunchDescription([
        DeclareLaunchArgument("robot", default_value="gote",
                              description="ロボットの手番 sente / gote（gote なら盤面認識を 180° 回す）"),
        DeclareLaunchArgument("arm_port", default_value="",
                              description="U2D2 のポート。空なら USB の ID（0403:6014）で探す"),
        DeclareLaunchArgument("lift_port", default_value="",
                              description="近藤アダプターのポート。空なら USB の ID（165c:0008）で探す"),
        DeclareLaunchArgument("think_ms", default_value="3000", description="AI の 1 手の思考時間 [ms]"),
        DeclareLaunchArgument("arm_node_delay", default_value="10.0",
                              description="ctrlz_arm を起動するまでの待ち時間 [s]"),
        OpaqueFunction(function=setup),
    ])
