from glob import glob
from setuptools import setup, find_packages

package_name = 'shogi_board_recognizer_ros'

setup(
    name=package_name,
    version='0.1.0',
    packages=find_packages(exclude=['test']),
    data_files=[
        ('share/ament_index/resource_index/packages', ['resource/' + package_name]),
        ('share/' + package_name, ['package.xml', 'README.md']),
        ('share/' + package_name + '/models', glob('models/*.pt')),
        ('share/' + package_name + '/launch', glob('launch/*.py')),
        ('share/' + package_name + '/config', glob('config/*.yaml')),
    ],
    install_requires=['setuptools'],
    zip_safe=True,
    maintainer='TODO',
    maintainer_email='todo@example.com',
    description='将棋盤の写真から盤面を認識して shogi/board_observation に配信する ROS 2 ノード',
    license='MIT',
    entry_points={
        'console_scripts': [
            'board_recognizer = shogi_board_recognizer_ros.node:main',
            'check_samples = shogi_board_recognizer_ros.check_samples:main',
            'pipeline_check = shogi_board_recognizer_ros.pipeline_check:main',
            'rs_color_publisher = shogi_board_recognizer_ros.rs_color_publisher:main',
        ],
    },
)
