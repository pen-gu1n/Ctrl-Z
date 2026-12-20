"""磁石リフトのノードを起動する。

  ros2 launch magnet_lift magnet_lift.launch.py
  ros2 launch magnet_lift magnet_lift.launch.py port:=/dev/ttyUSB0 lift_mm:=8.0
"""
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def generate_launch_description():
    args = [
        DeclareLaunchArgument("port", default_value="", description="空なら近藤のアダプターを自動で探す"),
        DeclareLaunchArgument("config_path", default_value="", description="空ならインストール先の config/lift_config.json"),
        DeclareLaunchArgument("lift_mm", default_value="-1.0", description="mag=False で上げる高さ [mm]。負なら設定ファイルの値"),
        DeclareLaunchArgument("mag_topic", default_value="mag", description="磁石の指令（std_msgs/Bool）"),
    ]
    node = Node(
        package="magnet_lift", executable="magnet_lift_node", name="magnet_lift", output="screen",
        parameters=[{
            "port": LaunchConfiguration("port"),
            "config_path": LaunchConfiguration("config_path"),
            "lift_mm": LaunchConfiguration("lift_mm"),
            "mag_topic": LaunchConfiguration("mag_topic"),
        }],
    )
    return LaunchDescription(args + [node])
