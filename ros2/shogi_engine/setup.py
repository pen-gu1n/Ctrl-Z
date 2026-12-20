from glob import glob

from setuptools import find_packages, setup

package_name = "shogi_engine"

setup(
    name=package_name,
    version="0.1.0",
    packages=find_packages(exclude=["test"]),
    data_files=[
        ("share/ament_index/resource_index/packages", ["resource/" + package_name]),
        ("share/" + package_name, ["package.xml"]),
        ("share/" + package_name + "/launch", glob("launch/*.launch.py")),
        ("share/" + package_name + "/config", glob("config/*.yaml")),
        ("share/" + package_name + "/weights", glob("weights/*.npz")),
    ],
    install_requires=["setuptools"],
    zip_safe=True,
    maintainer="kageyama-sha3",
    maintainer_email="kageyama-sha3@users.noreply.github.com",
    description="Shogi AI (alpha-beta search + NNUE evaluation on CPU) as a ROS 2 action server",
    license="BSD-3-Clause",
    tests_require=["pytest"],
    entry_points={
        "console_scripts": [
            "engine_node = shogi_engine.engine_node:main",
            "play = shogi_engine.play_node:main",
            "shogi_usi = shogi_engine.usi_main:main",
            "shogi_play = shogi_engine.cli:main",
        ],
    },
)
