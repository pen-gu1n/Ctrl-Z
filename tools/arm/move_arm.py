#!/usr/bin/env python3
import rclpy
from rclpy.node import Node
from rclpy.action import ActionClient
from geometry_msgs.msg import PoseStamped
from moveit_msgs.action import MoveGroup
from moveit_msgs.msg import Constraints, PositionConstraint, OrientationConstraint
from shape_msgs.msg import SolidPrimitive

class ArmTestNode(Node):
    def __init__(self):
        super().__init__('arm_test_node')
        self._action_client = ActionClient(self, MoveGroup, 'move_action')

    def run(self, x, y, z):
        self.get_logger().info('MoveIt アクションサーバーを探しています...')
        
        # サーバー接続を待機（通信イベントを回しながら確認）
        while not self._action_client.wait_for_server(timeout_sec=1.0):
            self.get_logger().warn('サーバー接続待ち...')
            rclpy.spin_once(self, timeout_sec=0.1)

        self.get_logger().info('サーバー接続完了。移動目標を作成します。')

        # リクエストの構築
        goal_msg = MoveGroup.Goal()
        goal_msg.request.group_name = 'panda_arm'
        goal_msg.request.num_planning_attempts = 10
        goal_msg.request.allowed_planning_time = 5.0
        goal_msg.planning_options.plan_only = False

        # 位置制約
        pos_constraint = PositionConstraint()
        pos_constraint.header.frame_id = 'panda_link0'
        pos_constraint.link_name = 'panda_link8'

        bounding_box = SolidPrimitive()
        bounding_box.type = SolidPrimitive.BOX
        bounding_box.dimensions = [0.02, 0.02, 0.02]

        target_pose = PoseStamped()
        target_pose.header.frame_id = 'panda_link0'
        target_pose.pose.position.x = float(x)
        target_pose.pose.position.y = float(y)
        target_pose.pose.position.z = float(z)
        
        # 手先を下に向けるクォータニオン
        target_pose.pose.orientation.x = 1.0
        target_pose.pose.orientation.y = 0.0
        target_pose.pose.orientation.z = 0.0
        target_pose.pose.orientation.w = 0.0

        pos_constraint.constraint_region.primitives.append(bounding_box)
        pos_constraint.constraint_region.primitive_poses.append(target_pose.pose)
        pos_constraint.weight = 1.0

        # 姿勢制約
        ori_constraint = OrientationConstraint()
        ori_constraint.header.frame_id = 'panda_link0'
        ori_constraint.link_name = 'panda_link8'
        ori_constraint.orientation = target_pose.pose.orientation
        ori_constraint.absolute_x_axis_tolerance = 0.1
        ori_constraint.absolute_y_axis_tolerance = 0.1
        ori_constraint.absolute_z_axis_tolerance = 0.1
        ori_constraint.weight = 1.0

        goal_constraints = Constraints()
        goal_constraints.position_constraints.append(pos_constraint)
        goal_constraints.orientation_constraints.append(ori_constraint)
        goal_msg.request.goal_constraints.append(goal_constraints)

        # 送信と待機
        self.get_logger().info(f'目標座標 (X={x}, Y={y}, Z={z}) へ送信中...')
        send_goal_future = self._action_client.send_goal_async(goal_msg)
        rclpy.spin_until_future_complete(self, send_goal_future)

        goal_handle = send_goal_future.result()
        if not goal_handle.accepted:
            self.get_logger().error('目標が MoveIt に拒否されました')
            return

        self.get_logger().info('動作計画を受理。アームが移動を開始します...')
        result_future = goal_handle.get_result_async()
        rclpy.spin_until_future_complete(self, result_future)
        
        result = result_future.result().result
        if result.error_code.val == 1:
            self.get_logger().info('移動成功！')
        else:
            self.get_logger().error(f'移動失敗 (エラーコード: {result.error_code.val})')

def main(args=None):
    rclpy.init(args=args)
    node = ArmTestNode()
    node.run(0.35, 0.0, 0.4)
    node.destroy_node()
    rclpy.shutdown()

if __name__ == '__main__':
    main()
