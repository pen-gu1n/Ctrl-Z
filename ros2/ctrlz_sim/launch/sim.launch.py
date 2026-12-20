"""Gazebo + MoveIt 2 で、CRANE-X7（Ctrl-Z のエンドエフェクタ付き）が将棋の駒を動かすシミュレーション。

  ros2 launch ctrlz_sim sim.launch.py                     # ロボットは後手側（play --side sente と組み合わせる）
  ros2 launch ctrlz_sim sim.launch.py robot_side:=sente   # ロボットが先手側（play --side gote と組み合わせる）
  ros2 launch ctrlz_sim sim.launch.py board_x:=0.25       # 盤の中心の位置（ロボットからの距離）[m]

起動するもの: Gazebo（机・盤・駒台・駒）、CRANE-X7 とコントローラ、ctrlz_piece_sim（磁石と人間の手の代わり）、
ctrlz_arm（to_arm を受け取ってアームを動かす）。将棋AIは別のターミナルで起動する（README 参照）。
"""
import os
import tempfile

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import (DeclareLaunchArgument, ExecuteProcess, OpaqueFunction,
                            RegisterEventHandler)
from launch.event_handlers import OnProcessExit
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node, SetParameter
from moveit_configs_utils import MoveItConfigsBuilder

WORLD = "ctrlz"

# CRANE-X7 の SRDF に足す、エンドエフェクタの衝突チェックの除外
EXTRA_SRDF = """
    <disable_collisions link1="ctrlz_ee_link" link2="crane_x7_gripper_base_link" reason="Adjacent" />
    <disable_collisions link1="ctrlz_ee_link" link2="crane_x7_gripper_finger_a_link" reason="User" />
    <disable_collisions link1="ctrlz_ee_link" link2="crane_x7_gripper_finger_b_link" reason="User" />
    <disable_collisions link1="ctrlz_ee_link" link2="crane_x7_wrist_link" reason="Never" />
    <disable_collisions link1="ctrlz_ee_link" link2="crane_x7_lower_arm_revolute_part_link" reason="Never" />
"""


def setup(context):
    from ctrlz_sim.layout import Layout
    from ctrlz_sim.pieces import board_from_sfen, make_pieces
    from ctrlz_sim.world import make_world

    share = get_package_share_directory("ctrlz_sim")
    robot_side = LaunchConfiguration("robot_side").perform(context)
    board_x = float(LaunchConfiguration("board_x").perform(context))
    board_y = float(LaunchConfiguration("board_y").perform(context))
    layout = Layout(robot_side, board_x, board_y)
    tmp = tempfile.mkdtemp(prefix="ctrlz_sim_")

    # ワールド（駒は平手の初期配置）
    world_file = os.path.join(tmp, "ctrlz.sdf")
    with open(world_file, "w") as f:
        cam = LaunchConfiguration("camera").perform(context)
        f.write(make_world(WORLD, share, layout, make_pieces(board_from_sfen("startpos"), layout),
                           camera=cam if cam else None))

    # SRDF（CRANE-X7 のもの + エンドエフェクタ）
    srdf_src = os.path.join(get_package_share_directory("crane_x7_moveit_config"), "config", "crane_x7.srdf")
    srdf = open(srdf_src).read().replace("</robot>", EXTRA_SRDF + "</robot>")
    srdf_file = os.path.join(tmp, "crane_x7_ctrlz.srdf")
    with open(srdf_file, "w") as f:
        f.write(srdf)

    xacro_file = os.path.join(share, "urdf", "ctrlz_crane_x7.urdf.xacro")
    moveit_config = (
        MoveItConfigsBuilder("crane_x7", package_name="crane_x7_moveit_config")
        .robot_description(file_path=xacro_file, mappings={
            "use_gazebo": "true",
            "servo_mesh": LaunchConfiguration("servo_mesh").perform(context),
            "gz_control_config_package": "ctrlz_sim",
            "gz_control_config_file_path": "config/controllers.yaml",
        })
        .robot_description_semantic(file_path=srdf_file)
        .planning_pipelines(pipelines=["ompl", "pilz_industrial_motion_planner"])
        .moveit_cpp(file_path=os.path.join(share, "config", "moveit_py.yaml"))
        .to_moveit_configs()
    )
    description = moveit_config.robot_description

    # Gazebo が package:// のメッシュを探せるように
    res = [os.path.dirname(get_package_share_directory(p)) for p in ("crane_x7_description", "ctrlz_sim")]
    env = {
        "GZ_SIM_SYSTEM_PLUGIN_PATH": os.environ.get("LD_LIBRARY_PATH", ""),
        "GZ_SIM_RESOURCE_PATH": os.pathsep.join(res + [os.environ.get("GZ_SIM_RESOURCE_PATH", "")]),
    }
    gz_args = ["gz", "sim", "-r", world_file, "--gui-config", os.path.join(share, "config", "gui.config")]
    if LaunchConfiguration("headless").perform(context) == "true":
        gz_args = ["gz", "sim", "-r", "-s", "--headless-rendering", world_file]
    elif not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
        raise RuntimeError(
            "画面（DISPLAY）が設定されていないので Gazebo の画面を開けません。"
            "WSL2 なら `export DISPLAY=:0` をしてから起動してください（`su - ユーザー名` で切り替えると消えます）。"
            "画面なしで動かすときは headless:=true")
    gz = ExecuteProcess(cmd=gz_args, output="screen", additional_env=env)

    rsp = Node(package="robot_state_publisher", executable="robot_state_publisher",
               parameters=[description], output="screen")
    spawn = Node(package="ros_gz_sim", executable="create", output="screen",
                 arguments=["-world", WORLD, "-topic", "/robot_description", "-name", "crane_x7", "-z", "0.0"])
    bridge = Node(package="ros_gz_bridge", executable="parameter_bridge", output="screen", arguments=[
        "/clock@rosgraph_msgs/msg/Clock[gz.msgs.Clock",
        "/world/%s/set_pose@ros_gz_interfaces/srv/SetEntityPose" % WORLD,
        "/ctrlz/camera@sensor_msgs/msg/Image[gz.msgs.Image",
    ])

    def spawner(name):
        return Node(package="controller_manager", executable="spawner", output="screen",
                    arguments=[name, "--controller-manager-timeout", "60"])

    jsb = spawner("joint_state_controller")
    arm = spawner("crane_x7_arm_controller")
    grip = spawner("crane_x7_gripper_controller")
    mag = spawner("ctrlz_magnet_controller")

    common = {"robot_side": robot_side, "board_x": board_x, "board_y": board_y}
    piece_sim = Node(package="ctrlz_sim", executable="piece_sim", output="screen",
                     parameters=[dict(common, world=WORLD)])
    arm_cfg = moveit_config.to_dict()
    arm_cfg.update(common)
    arm_cfg["reach_sweep"] = LaunchConfiguration("reach_sweep").perform(context) == "true"
    arm_cfg["use_sim_time"] = True
    # Gazebo ではアームが目標から少しずれて止まるので、実行開始時のずれの許容を少し広げる
    arm_cfg["trajectory_execution.allowed_start_tolerance"] = 0.03
    arm_node = Node(package="ctrlz_sim", executable="arm", output="screen", parameters=[arm_cfg])

    return [
        gz, rsp, spawn, bridge, piece_sim,
        RegisterEventHandler(OnProcessExit(target_action=spawn, on_exit=[jsb])),
        RegisterEventHandler(OnProcessExit(target_action=jsb, on_exit=[arm, grip, mag])),
        RegisterEventHandler(OnProcessExit(target_action=mag, on_exit=[arm_node])),
    ]


def generate_launch_description():
    return LaunchDescription([
        DeclareLaunchArgument("robot_side", default_value="gote", choices=["sente", "gote"],
                              description="ロボットが座る側（AIの手番）"),
        DeclareLaunchArgument("board_x", default_value="0.235", description="盤の中心のX [m]（ロボットの正面方向）"),
        DeclareLaunchArgument("board_y", default_value="0.0", description="盤の中心のY [m]"),
        DeclareLaunchArgument("servo_mesh", default_value="false",
                              description="サーボを CAD の形で表示する（meshes/ee/servo.stl を自分で作ったとき）"),
        DeclareLaunchArgument("reach_sweep", default_value="false", choices=["true", "false"],
                              description="起動時に、盤の位置ごとにアームが届く範囲を調べて表示する"),
        DeclareLaunchArgument("camera", default_value="",
                              description='確認用カメラの位置 "x y z roll pitch yaw"（/ctrlz/camera に画像を出す）'),
        DeclareLaunchArgument("headless", default_value="false", choices=["true", "false"],
                              description="Gazebo の画面を出さない"),
        SetParameter(name="use_sim_time", value=True),
        OpaqueFunction(function=setup),
    ])
