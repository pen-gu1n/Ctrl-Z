from glob import glob
from setuptools import setup, find_packages

package_name = 'magnet_lift'

setup(
    name=package_name,
    version='0.1.0',
    packages=find_packages(exclude=['test']),
    data_files=[
        ('share/ament_index/resource_index/packages', ['resource/' + package_name]),
        ('share/' + package_name, ['package.xml', 'README.md']),
        ('share/' + package_name + '/config', glob('config/*.json')),
        ('share/' + package_name + '/launch', glob('launch/*.py')),
    ],
    install_requires=['setuptools'],
    zip_safe=True,
    maintainer='TODO',
    maintainer_email='todo@example.com',
    description='磁石リフト（KRS-3304）をコマンドと ROS 2 から動かす',
    license='MIT',
    entry_points={
        'console_scripts': [
            'ics_lift = magnet_lift.ics_lift:main',
            'magnet_lift_node = magnet_lift.node:main',
        ],
    },
)
