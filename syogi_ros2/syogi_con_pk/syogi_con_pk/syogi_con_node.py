import rclpy
from rclpy.node import Node
from trajectory_msgs.msg import JointTrajectory, JointTrajectoryPoint
from builtin_interfaces.msg import Duration
from syogi_interfaces.msg import ToArm
from std_msgs.msg import Bool
import time
import math

from rclpy.callback_groups import MutuallyExclusiveCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from moveit_msgs.srv import GetPositionIK
from geometry_msgs.msg import PoseStamped

JOINTS = [
    'crane_x7_shoulder_fixed_part_pan_joint',
    'crane_x7_shoulder_revolute_part_tilt_joint',
    'crane_x7_upper_arm_revolute_part_twist_joint',
    'crane_x7_upper_arm_revolute_part_rotate_joint',
    'crane_x7_lower_arm_fixed_part_joint',
    'crane_x7_lower_arm_revolute_part_joint',
    'crane_x7_wrist_joint',
]

INIT_WAYPOINTS = [([0.0, 0.0, 0.0, -0.0, 0.0, -1.3, -1.6], 3),]
NARU_WAYPOINTS_1 = [([0.0, 0.0, 0.0, -0.0, 0.0, -1.3, 1.6], 3),]
NARU_WAYPOINTS_2 = [([0.0, 0.0, 0.0, -0.0, 0.0, -1.3, 1.6], 3),]
NARU_WAYPOINTS_3 = [([0.0, 0.0, 0.0, -0.0, 0.0, -1.3, 1.6], 3),]
PICK_Z = 0.055
PLACE_Z = 0.055
MOVE_Z = 0.110

GROUP = 'arm'
TIP_LINK = 'crane_x7_gripper_base_link'
BASE_FRAME = 'base_link'
DOWN_QUAT = (1.000, 0.000, 0.000, 0.000)

# 盤面位置 m x縦 y横 右下00
MG_Y = 0.030# アームオフセット
MG_Z = 0.095# アームオフセット

BLX = 0.100#盤面左下端x
BLY = -0.155#盤面左下端y
P_X = 0.0401#盤面1マス縦
P_Y = 0.0347#盤面1マス横
P_N = 0.0005#盤面1マス隙間

M_BLX = -0.150#持ち駒左下端x
M_BLY = 0.400#持ち駒左下端y
M_P_X = 0.0381#持ち駒1マス横
M_P_Y = 0.0347#持ち駒1マス縦
M_P_N = 0.0005#持ち駒1マス隙間

class Syogi_con(Node):
    def __init__(self):
        super().__init__('syogi_con_node')
        self.pub_arm = self.create_publisher(JointTrajectory, '/crane_x7_arm_controller/joint_trajectory', 10)
        time.sleep(2.0)
        self.ik_group = MutuallyExclusiveCallbackGroup()
        self.ik_client = self.create_client(GetPositionIK, '/compute_ik', callback_group=self.ik_group)
        while not self.ik_client.wait_for_service(timeout_sec=1.0):
            self.get_logger().info('compute_ik の起動を待っています...')
        self.get_logger().info('サブパブ設定1')
        self.move_x7(INIT_WAYPOINTS)
        self.sub = self.create_subscription(ToArm, 'to_arm', self.ms_callback, 10)
        self.pub_mag = self.create_publisher(Bool, 'mag', 10)
        self.pub_status = self.create_publisher(Bool, 'status', 10)

    def ms_callback(self,msg):
        # 動作開始
        status_msg = Bool()
        status_msg.data = True
        self.pub_status.publish(status_msg)
        if msg.utigoma != 0:
            # 掴む位置に移動1
            x,y = self.xy_to_m(msg.pick_x,msg.pick_y)
            move_waypoints = self.ik(x,y,MOVE_Z+MG_Z)
            self.move_x7([(move_waypoints,3)])
            # 磁石ON
            mag_msg = Bool()
            mag_msg.data = True
            self.pub_mag.publish(mag_msg)
            time.sleep(5.0)
            # 掴む位置に移動2
            move_waypoints = self.ik(x,y,PICK_Z+MG_Z)
            self.move_x7([(move_waypoints,1)])
            time.sleep(3.0)
            # 掴む位置に移動3
            move_waypoints = self.ik(x,y,MOVE_Z+MG_Z)
            self.move_x7([(move_waypoints,1)])
            time.sleep(3.0)

            # 置く位置移動1
            x,y = self.xy_to_m(msg.place_x,msg.place_y)
            move_waypoints = self.ik(x,y,MOVE_Z+MG_Z)
            self.move_x7([(move_waypoints,3)])
            time.sleep(5.0)
            # 置く位置移動2
            move_waypoints = self.ik(x,y,PLACE_Z+MG_Z)
            self.move_x7([(move_waypoints,1)])
            time.sleep(2.0)
            # 離す
            mag_msg = Bool()
            mag_msg.data = False
            self.pub_mag.publish(mag_msg)
            time.sleep(4.0)
            # 置く位置移動3
            move_waypoints = self.ik(x,y,MOVE_Z+MG_Z)
            self.move_x7([(move_waypoints,1)])
            time.sleep(3.0)


        else:
            if msg.take != 0:
                # 取る位置移動1
                x,y = self.xy_to_m(msg.place_x,msg.place_y)
                move_waypoints = self.ik(x,y,MOVE_Z+MG_Z)
                self.move_x7([(move_waypoints,3)])
                time.sleep(5.0)
                # 取る位置移動2
                move_waypoints = self.ik(x,y,PLACE_Z+MG_Z)
                self.move_x7([(move_waypoints,1)])
                time.sleep(3.0)
                # 取る位置移動3
                move_waypoints = self.ik(x,y,MOVE_Z+MG_Z)
                self.move_x7([(move_waypoints,1)])
                time.sleep(3.0)

                # 置く位置移動1
                x,y = self.xy_to_m(msg.place_x,msg.place_y)
                move_waypoints = self.ik(x,y,MOVE_Z+MG_Z)
                self.move_x7([(move_waypoints,3)])
                time.sleep(5.0)
                # 置く位置移動2
                move_waypoints = self.ik(x,y,PLACE_Z+MG_Z)
                self.move_x7([(move_waypoints,1)])
                time.sleep(2.0)
                # 離す
                mag_msg = Bool()
                mag_msg.data = False
                self.pub_mag.publish(mag_msg)
                time.sleep(4.0)
                # 置く位置移動3
                move_waypoints = self.ik(x,y,MOVE_Z+MG_Z)
                self.move_x7([(move_waypoints,1)])
                time.sleep(3.0)
            # 掴む位置に移動1
            x,y = self.xy_to_m(msg.pick_x,msg.pick_y)
            move_waypoints = self.ik(x,y,MOVE_Z+MG_Z)
            self.move_x7([(move_waypoints,3)])
            # 磁石ON
            mag_msg = Bool()
            mag_msg.data = True
            self.pub_mag.publish(mag_msg)
            time.sleep(5.0)
            # 掴む位置に移動2
            move_waypoints = self.ik(x,y,PICK_Z+MG_Z)
            self.move_x7([(move_waypoints,1)])
            time.sleep(3.0)
            # 掴む位置に移動3
            move_waypoints = self.ik(x,y,MOVE_Z+MG_Z)
            self.move_x7([(move_waypoints,1)])
            time.sleep(3.0)

            # 成る
            if msg.naruka == 1:
                self.move_x7(NARU_WAYPOINTS)
                time.sleep(5.0)

            # 置く位置移動1
            x,y = self.xy_to_m(msg.place_x,msg.place_y)
            move_waypoints = self.ik(x,y,MOVE_Z+MG_Z)
            self.move_x7([(move_waypoints,3)])
            time.sleep(5.0)
            # 置く位置移動2
            move_waypoints = self.ik(x,y,PLACE_Z+MG_Z)
            self.move_x7([(move_waypoints,1)])
            time.sleep(2.0)
            # 離す
            mag_msg = Bool()
            mag_msg.data = False
            self.pub_mag.publish(mag_msg)
            time.sleep(4.0)
            # 置く位置移動3
            move_waypoints = self.ik(x,y,MOVE_Z+MG_Z)
            self.move_x7([(move_waypoints,1)])
            time.sleep(4.0)

        # 初期位置戻る
        self.move_x7(INIT_WAYPOINTS)
        time.sleep(5.0)
        # 1処理終了
        status_msg = Bool()
        status_msg.data = False
        self.pub_status.publish(status_msg)

    def ik(self, x, y, z, yaw = -math.pi/2, seed=None):
        req = GetPositionIK.Request()
        req.ik_request.group_name = GROUP
        req.ik_request.ik_link_name = TIP_LINK
        req.ik_request.avoid_collisions = False
        req.ik_request.timeout = Duration(sec=1)

        if seed is not None:
            js = req.ik_request.robot_state.joint_state
            js.name = list(JOINTS)
            js.position = list(seed)
        ps = PoseStamped()
        ps.header.frame_id = BASE_FRAME
        ps.pose.position.x = x
        ps.pose.position.y = y
        ps.pose.position.z = z
        # DOWN_QUAT (1,0,0,0) を、鉛直軸まわりに yaw だけ回した向き
        ps.pose.orientation.x = math.cos(yaw / 2)
        ps.pose.orientation.y = math.sin(yaw / 2)
        ps.pose.orientation.z = 0.0
        ps.pose.orientation.w = 0.0
        req.ik_request.pose_stamped = ps

        future = self.ik_client.call_async(req)
        while not future.done():
            time.sleep(0.01)
        res = future.result()

        if res.error_code.val != 1:
            self.get_logger().warning(f'IK失敗 error_code={res.error_code.val} ({x:.3f}, {y:.3f}, {z:.3f})')
            return None
        js = res.solution.joint_state
        table = dict(zip(js.name, js.position))
        return [table[j] for j in JOINTS]

    def xy_to_m(self,x,y):
        # mで返す
        y = BLY+P_Y*(9-y+0.5)+P_N*(9-y)+MG_Y
        x = BLX+P_X*(x-0.5)+P_N*(x-1)
        return x,y

    def utigoma_to_m(self,x,y):
        # mで返す
        y = BLY+P_Y*(9-y+0.5)+P_N*(9-y)+MG_Y
        x = BLX+P_X*(x-0.5)+P_N*(x-1)
        return x,y

    def move_x7(self,waypoint):
        msg = JointTrajectory()
        msg.joint_names = JOINTS
        for positions, t in waypoint:
            p = JointTrajectoryPoint()
            p.positions = positions
            p.time_from_start = Duration(sec=t)
            msg.points.append(p)
        self.pub_arm.publish(msg)

def main():
    rclpy.init()
    node = Syogi_con()
    executor = MultiThreadedExecutor()
    executor.add_node(node)
    try:
        executor.spin()
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        rclpy.shutdown()
