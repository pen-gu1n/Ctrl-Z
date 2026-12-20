"""将棋AIのノードを起動する。

  ros2 launch shogi_engine engine.launch.py
  ros2 launch shogi_engine engine.launch.py weights_path:=/path/to/nnue.npz default_time_ms:=5000
  ros2 launch shogi_engine engine.launch.py backend:=python   # Python版エンジンで動かす
"""
import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue


def generate_launch_description():
    config = os.path.join(get_package_share_directory("shogi_engine"), "config", "engine.yaml")
    weights = LaunchConfiguration("weights_path")
    time_ms = LaunchConfiguration("default_time_ms")
    backend = LaunchConfiguration("backend")
    return LaunchDescription([
        DeclareLaunchArgument("weights_path", default_value="",
                              description="評価関数ファイル（.npz）。空ならパッケージ内の weights/nnue.npz"),
        DeclareLaunchArgument("default_time_ms", default_value="3000",
                              description="1手あたりの思考時間 [ms]"),
        DeclareLaunchArgument("backend", default_value="auto",
                              description="auto（C++版があれば使う） / cpp / python"),
        Node(
            package="shogi_engine",
            executable="engine_node",
            name="shogi_engine",
            output="screen",
            parameters=[config, {
                "weights_path": ParameterValue(weights, value_type=str),
                "default_time_ms": ParameterValue(time_ms, value_type=int),
                "backend": ParameterValue(backend, value_type=str),
            }],
        ),
    ])
