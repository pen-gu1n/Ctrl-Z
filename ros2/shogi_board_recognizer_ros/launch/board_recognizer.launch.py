"""ros2 launch shogi_board_recognizer_ros board_recognizer.launch.py rotate_180:=true device:=cpu"""
import os
from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def generate_launch_description():
    cfg = os.path.join(get_package_share_directory('shogi_board_recognizer_ros'), 'config', 'board_recognizer.yaml')
    args = [('image_topic', '/image_raw'), ('rotate_180', 'false'), ('max_rate', '2.0'),
            ('device', 'cuda'), ('publish_debug', 'false')]
    overrides = {}
    for name, default in args:
        overrides[name] = LaunchConfiguration(name)
    return LaunchDescription(
        [DeclareLaunchArgument(n, default_value=d) for n, d in args] + [
            Node(package='shogi_board_recognizer_ros', executable='board_recognizer', name='board_recognizer',
                 output='screen', parameters=[cfg, overrides]),
        ])
