from glob import glob

from setuptools import find_packages, setup

package_name = 'syogi_con_pk'

setup(
    name=package_name,
    version='0.0.0',
    packages=find_packages(exclude=['test']),
    data_files=[
        ('share/ament_index/resource_index/packages',
            ['resource/' + package_name]),
        ('share/' + package_name, ['package.xml']),
        ('share/' + package_name + '/launch', glob('launch/*.launch.py')),
    ],
    package_data={'': ['py.typed']},
    install_requires=['setuptools'],
    zip_safe=True,
    maintainer='keiji_sunny',
    maintainer_email='keiji.sleep@gmail.com',
    description='TODO: Package description',
    license='TODO: License declaration',
    extras_require={
        'test': [
            'pytest',
        ],
    },
    entry_points={
        'console_scripts': [
            'syogi_con_node = syogi_con_pk.syogi_con_node:main',
            'calib_jog = syogi_con_pk.calib_jog:main',
            'ctrlz_arm = syogi_con_pk.ctrlz_arm_node:main',
        ],
    },
)
