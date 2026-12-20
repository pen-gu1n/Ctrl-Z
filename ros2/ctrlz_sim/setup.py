import os
from glob import glob

from setuptools import find_packages, setup

package_name = "ctrlz_sim"


def tree(d):
    """d 以下のファイルを、ディレクトリ構造を保ったまま share に入れる"""
    out = []
    for root, _, files in os.walk(d):
        if files:
            out.append((os.path.join("share", package_name, root), [os.path.join(root, f) for f in files]))
    return out


setup(
    name=package_name,
    version="0.1.0",
    packages=find_packages(exclude=["test"]),
    data_files=[
        ("share/ament_index/resource_index/packages", ["resource/" + package_name]),
        ("share/" + package_name, ["package.xml"]),
        ("share/" + package_name + "/launch", glob("launch/*.launch.py")),
        ("share/" + package_name + "/config", glob("config/*")),
        ("share/" + package_name + "/urdf", glob("urdf/*")),
    ] + tree("meshes"),
    install_requires=["setuptools"],
    zip_safe=True,
    maintainer="kageyama-sha3",
    maintainer_email="kageyama-sha3@users.noreply.github.com",
    description="CRANE-X7 + Ctrl-Z end effector shogi simulation",
    license="BSD-3-Clause",
    tests_require=["pytest"],
    entry_points={
        "console_scripts": [
            "arm = ctrlz_sim.arm_node:main",
            "piece_sim = ctrlz_sim.piece_sim_node:main",
            "human_move = ctrlz_sim.human_move:main",
        ],
    },
)
