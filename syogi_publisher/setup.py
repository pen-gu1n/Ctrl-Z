from setuptools import find_packages, setup

package_name = 'syogi_publisher'

setup(
    name=package_name,
    version='0.0.0',
    packages=find_packages(exclude=['test']),
    data_files=[
        ('share/ament_index/resource_index/packages',
            ['resource/' + package_name]),
        ('share/' + package_name, ['package.xml']),
    ],
    install_requires=['setuptools'],
    zip_safe=True,
    maintainer='panda',
    maintainer_email='jianerlanghuiliang@gmail.com',
    description='TODO: Package description',
    license='TODO: License declaration',
    extras_require={
        'test': [
            'pytest',
        ],
    },
    entry_points={
        'console_scripts': [
		'to_arm_pub = syogi_publisher.to_arm_pub:main',
		'ai_bridge = syogi_publisher.shogi_ai_bridge:main',
        ],
    },
)
