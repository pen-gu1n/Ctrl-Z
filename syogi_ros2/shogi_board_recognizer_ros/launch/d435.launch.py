"""RealSense D435 のカラー画像で実物の盤を認識し、shogi/board_observation に配信する。

  ros2 launch shogi_board_recognizer_ros d435.launch.py                    # 画像の上が後手側（ロボット側）
  ros2 launch shogi_board_recognizer_ros d435.launch.py rotate_180:=true   # 画像の上が先手側（人間側）

起動するもの: カメラ（カラーだけ、深度なし）と board_recognizer（確認用画像つき）。
カメラは既定で rs_color_publisher（pyrealsense2 で読む）。realsense2_camera 4.59.2 は Lyrical では
起動時に「Error starting device: depth_module.enable_auto_exposure」で止まって画像が出ないため。
直った版が入ったら camera_driver:=realsense2_camera で元の方法に戻せる。D435i でも同じように動く。
確認用画像は `ros2 run rqt_image_view rqt_image_view /shogi/board_debug` で見る。

PyTorch は ~/venvs/shogi（scripts/setup_vision_lyrical.sh で作る仮想環境）から読み込む。
別の場所なら SHOGI_TORCH_VENV=<仮想環境のフォルダ> を設定してから起動する。
"""
import glob
import os
import sys

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, IncludeLaunchDescription
from launch.conditions import LaunchConfigurationEquals
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node

COLOR_TOPIC = "/camera/camera/color/image_raw"


def torch_pythonpath():
    """仮想環境の site-packages を PYTHONPATH の先頭に足したもの（ROS と同じ Python の版のもの）"""
    venv = os.path.expanduser(os.environ.get("SHOGI_TORCH_VENV", "~/venvs/shogi"))
    py = "python%d.%d" % sys.version_info[:2]
    paths = glob.glob(os.path.join(venv, "lib", py, "site-packages"))
    rest = os.environ.get("PYTHONPATH", "")
    return os.pathsep.join(paths + ([rest] if rest else []))


def generate_launch_description():
    cfg = os.path.join(get_package_share_directory("shogi_board_recognizer_ros"), "config", "board_recognizer.yaml")
    rs_launch = os.path.join(get_package_share_directory("realsense2_camera"), "launch", "rs_launch.py")
    camera = IncludeLaunchDescription(
        PythonLaunchDescriptionSource(rs_launch),
        launch_arguments={
            "rgb_camera.color_profile": LaunchConfiguration("color_profile"),
            "enable_color": "true",
            "enable_depth": "false",
            "enable_infra1": "false",
            "enable_infra2": "false",
        }.items(),
        condition=LaunchConfigurationEquals("camera_driver", "realsense2_camera"),
    )
    camera_py = Node(
        package="shogi_board_recognizer_ros", executable="rs_color_publisher", name="rs_color_publisher",
        output="screen",
        parameters=[{"topic": COLOR_TOPIC, "profile": LaunchConfiguration("color_profile")}],
        condition=LaunchConfigurationEquals("camera_driver", "pyrealsense2"),
    )
    recognizer = Node(
        package="shogi_board_recognizer_ros", executable="board_recognizer", name="board_recognizer",
        output="screen",
        parameters=[cfg, {
            "image_topic": COLOR_TOPIC,
            "rotate_180": LaunchConfiguration("rotate_180"),
            "device": LaunchConfiguration("device"),
            "max_rate": LaunchConfiguration("max_rate"),
            "publish_debug": True,
            "print_board": LaunchConfiguration("print_board"),
        }],
        additional_env={"PYTHONPATH": torch_pythonpath()},
    )
    return LaunchDescription([
        DeclareLaunchArgument("rotate_180", default_value="false",
                              description="画像の上が先手側（人間側）なら true"),
        DeclareLaunchArgument("color_profile", default_value="1920x1080x15",
                              description="D435 のカラー画像の大きさと fps（幅x高さxfps）"),
        DeclareLaunchArgument("device", default_value="cuda", description="cuda / cpu"),
        DeclareLaunchArgument("max_rate", default_value="2.0", description="1秒あたりの最大認識回数"),
        DeclareLaunchArgument("print_board", default_value="true", description="認識するたびに盤面図をログに出す"),
        DeclareLaunchArgument("camera_driver", default_value="pyrealsense2",
                              description="pyrealsense2（既定）/ realsense2_camera"),
        camera,
        camera_py,
        recognizer,
    ])
