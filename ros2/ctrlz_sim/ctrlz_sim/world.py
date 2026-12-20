"""Gazebo のワールド（SDF）を作る: 机・盤・駒台・駒。"""
import os

from .layout import BOARD_T, KOMADAI_SIZE, KOMADAI_T
from .pieces import HIDDEN_Z

# 駒の種類 → メッシュの形
SHAPE_OF = {"P": "P", "L": "L", "N": "N", "S": "S", "G": "G", "B": "B", "R": "R", "K": "K"}


def _pose(x, y, z, yaw=0.0):
    return "%.5f %.5f %.5f 0 0 %.5f" % (x, y, z, yaw)


def _piece_model(name, mesh, pose):
    return """
    <model name="{name}">
      <static>true</static>
      <pose>{pose}</pose>
      <link name="link">
        <visual name="visual">
          <geometry><mesh><uri>{mesh}</uri></mesh></geometry>
        </visual>
      </link>
    </model>""".format(name=name, mesh=mesh, pose=pose)


CAMERA = """
    <plugin filename="gz-sim-sensors-system" name="gz::sim::systems::Sensors">
      <render_engine>ogre2</render_engine>
    </plugin>
    <model name="ctrlz_camera">
      <static>true</static>
      <pose>{pose}</pose>
      <link name="link">
        <sensor name="camera" type="camera">
          <camera>
            <horizontal_fov>0.95</horizontal_fov>
            <image><width>1280</width><height>800</height></image>
            <clip><near>0.02</near><far>10</far></clip>
          </camera>
          <always_on>1</always_on>
          <update_rate>5</update_rate>
          <topic>ctrlz/camera</topic>
        </sensor>
      </link>
    </model>"""


def make_world(name, share_dir, layout, pieces, camera=None):
    """camera: 確認用カメラの位置 "x y z roll pitch yaw"（None ならカメラなし）"""
    mesh_dir = os.path.join(share_dir, "meshes")
    models = []
    # 盤（上面が z=BOARD_T）
    models.append("""
    <model name="shogi_board">
      <static>true</static>
      <pose>{pose}</pose>
      <link name="link">
        <visual name="visual">
          <geometry><mesh><uri>file://{mesh}</uri></mesh></geometry>
        </visual>
        <collision name="collision">
          <pose>0 0 -0.001 0 0 0</pose>
          <geometry><box><size>0.3635 0.3325 0.002</size></box></geometry>
        </collision>
      </link>
    </model>""".format(pose=_pose(layout.board_x, layout.board_y, BOARD_T),
                       mesh=os.path.join(mesh_dir, "board", "board.obj")))
    # 駒台
    for robots, label in ((True, "robot"), (False, "human")):
        cx, cy = layout.komadai_center(robots)
        models.append("""
    <model name="komadai_{label}">
      <static>true</static>
      <pose>{pose}</pose>
      <link name="link">
        <visual name="visual">
          <geometry><box><size>{sx} {sy} {t}</size></box></geometry>
          <material><ambient>0.55 0.35 0.18 1</ambient><diffuse>0.55 0.35 0.18 1</diffuse></material>
        </visual>
      </link>
    </model>""".format(label=label, pose=_pose(cx, cy, KOMADAI_T / 2), sx=KOMADAI_SIZE[0], sy=KOMADAI_SIZE[1],
                       t=KOMADAI_T))
    # 駒（表と裏）
    for p in pieces:
        mesh = "file://" + os.path.join(mesh_dir, "pieces", SHAPE_OF[p.kind] + ".obj")
        front = _pose(p.x, p.y, p.z, p.yaw) if not p.promoted else _pose(*p.hidden_pose(False))
        models.append(_piece_model(p.name, mesh, front))
        if p.pro_name:
            mesh = "file://" + os.path.join(mesh_dir, "pieces", SHAPE_OF[p.kind] + "_pro.obj")
            back = _pose(p.x, p.y, p.z, p.yaw) if p.promoted else _pose(*p.hidden_pose(True))
            models.append(_piece_model(p.pro_name, mesh, back))

    if camera:
        models.append(CAMERA.format(pose=camera))
    return """<?xml version="1.0"?>
<sdf version="1.9">
  <world name="{name}">
    <physics name="1ms" type="ignored">
      <max_step_size>0.001</max_step_size>
      <real_time_factor>1.0</real_time_factor>
    </physics>
    <plugin filename="gz-sim-physics-system" name="gz::sim::systems::Physics"/>
    <plugin filename="gz-sim-user-commands-system" name="gz::sim::systems::UserCommands"/>
    <plugin filename="gz-sim-scene-broadcaster-system" name="gz::sim::systems::SceneBroadcaster"/>
    <scene>
      <ambient>0.6 0.6 0.6 1</ambient>
      <background>0.8 0.85 0.9 1</background>
      <grid>false</grid>
    </scene>
    <light type="directional" name="sun">
      <cast_shadows>true</cast_shadows>
      <pose>0 0 3 0 0 0</pose>
      <diffuse>0.9 0.9 0.9 1</diffuse>
      <specular>0.2 0.2 0.2 1</specular>
      <direction>-0.3 0.2 -0.9</direction>
    </light>
    <model name="table">
      <static>true</static>
      <pose>0.25 0 -0.02 0 0 0</pose>
      <link name="link">
        <visual name="visual">
          <geometry><box><size>1.0 1.0 0.04</size></box></geometry>
          <material><ambient>0.75 0.68 0.58 1</ambient><diffuse>0.75 0.68 0.58 1</diffuse></material>
        </visual>
        <collision name="collision">
          <geometry><box><size>1.0 1.0 0.04</size></box></geometry>
        </collision>
      </link>
    </model>
    {models}
  </world>
</sdf>
""".format(name=name, models="".join(models))


__all__ = ["make_world", "HIDDEN_Z"]
