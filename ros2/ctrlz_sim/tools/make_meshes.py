#!/usr/bin/env python3
"""Ctrl-Z の CAD（STEP）から、シミュレーション用のメッシュとテクスチャを作る。

  python3 tools/make_meshes.py <Ctrl-Z の cad ディレクトリ> [--font フォント.ttc]

必要なもの: pip install gmsh numpy pillow （ROSとは別の venv で十分）
出力先: このパッケージの meshes/ （ee/, pieces/, board/）。単位はメートル。

- ee/      : assembly_down.step（磁石昇降機構）。STEP の座標のまま（mm → m）。
             ピニオンだけは回転軸が原点になるようにずらす
             --servo で KRS3300_scale.stp を渡したときだけ servo.stl（再配布できないので .gitignore で除外）
             cad/end_effector_robot.step（アームへの取り付け部品）→ mount.stl, grip_block.stl
- pieces/  : 駒の本体（文字の立体は使わず、文字は上面のテクスチャで描く）
             原点 = 2つの磁石の中点の真下（駒の底面）、+X = 駒の先（とがった方）、+Z = 上
- board/   : 将棋盤（上面に罫線のテクスチャ）。原点 = 盤の中心、上面が z=0
"""
import argparse
import os
import sys

import gmsh
import numpy as np
from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "..", "meshes")

# 駒の形（STEPファイル名）と、各駒の種類で使う形・文字
SHAPES = {
    "fu": "Syogi koma(歩).step",
    "kyo": "Syogi koma(香).step",
    "kei": "Syogi koma(桂).step",
    "kinGin": "Syogi koma(金,銀).step",
    "kakuHi": "Syogi koma(角,飛).step",
}
# 種類: (形, 表の文字, 裏の文字)。裏がないものは None
KINDS = {
    "P": ("fu", "歩", "と"),
    "L": ("kyo", "香", "杏"),
    "N": ("kei", "桂", "圭"),
    "S": ("kinGin", "銀", "全"),
    "G": ("kinGin", "金", None),
    "B": ("kakuHi", "角", "馬"),
    "R": ("kakuHi", "飛", "龍"),
    "K": ("kakuHi", "王", None),   # 王将のモデルはないので角・飛の形を使う
}
WOOD = (232, 196, 128)


def load_step(path):
    gmsh.clear()
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", 24)
    gmsh.option.setNumber("Mesh.MeshSizeMax", 3.0)
    gmsh.model.occ.importShapes(path)
    gmsh.model.occ.synchronize()
    gmsh.model.mesh.generate(2)
    return gmsh.model.getEntities(3)


def triangles(vols):
    """体積 vols の表面の三角形を (N,3,3) [mm] で返す"""
    tris = []
    for d, t in vols:
        for _, s in gmsh.model.getBoundary([(d, t)], oriented=False):
            types, _, nodes = gmsh.model.mesh.getElements(2, abs(s))
            ntag, coord, _ = gmsh.model.mesh.getNodes(2, abs(s), includeBoundary=True)
            pos = {int(n): coord[3 * i:3 * i + 3] for i, n in enumerate(ntag)}
            for ty, nd in zip(types, nodes):
                if ty != 2:
                    continue
                for k in range(0, len(nd), 3):
                    tris.append([pos[int(nd[k + j])] for j in range(3)])
    return np.array(tris, dtype=float)


def write_stl(path, tris):
    tris = np.asarray(tris, dtype=np.float32)
    n = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)
    with open(path, "wb") as f:
        f.write(b"ctrlz_sim".ljust(80, b" "))
        f.write(np.uint32(len(tris)).tobytes())
        rec = np.zeros(len(tris), dtype=[("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")])
        rec["n"], rec["v"] = n, tris
        f.write(rec.tobytes())


def write_obj(path, tris, uv_of, mtl_name, texture):
    """三角形と、頂点→UV の関数から OBJ + MTL を書く"""
    base = os.path.splitext(os.path.basename(path))[0]
    with open(os.path.splitext(path)[0] + ".mtl", "w") as f:
        f.write("newmtl %s\nKa 0.3 0.3 0.3\nKd 0.9 0.9 0.9\nKs 0.05 0.05 0.05\nNs 10\nmap_Kd %s\n" % (mtl_name, texture))
    with open(path, "w") as f:
        f.write("mtllib %s.mtl\nusemtl %s\n" % (base, mtl_name))
        for t in tris:
            for v in t:
                f.write("v %.6f %.6f %.6f\n" % tuple(v))
        for t in tris:
            for v in t:
                f.write("vt %.5f %.5f\n" % uv_of(v))
        # 法線（面ごと）。ないと Gazebo で陰影もテクスチャも付かない
        tr = np.asarray(tris, dtype=float)
        nrm = np.cross(tr[:, 1] - tr[:, 0], tr[:, 2] - tr[:, 0])
        nrm /= np.maximum(np.linalg.norm(nrm, axis=1, keepdims=True), 1e-12)
        for nv in nrm:
            f.write("vn %.5f %.5f %.5f\n" % tuple(nv))
        for i in range(len(tris)):
            a = 3 * i + 1
            f.write("f %d/%d/%d %d/%d/%d %d/%d/%d\n" % (a, a, i + 1, a + 1, a + 1, i + 1, a + 2, a + 2, i + 1))


def bbox(tris):
    p = tris.reshape(-1, 3)
    return p.min(0), p.max(0)


# ---------------------------------------------------------------- エンドエフェクタ
def make_servo(servo_step):
    """サーボ（KRS3300_scale.stp）のメッシュ。配布元の利用条件で再配布できないので、
    servo.stl はリポジトリに入れない（.gitignore）。ない人は URDF の箱で表示される"""
    out = os.path.join(OUT, "ee")
    os.makedirs(out, exist_ok=True)
    tr = triangles(load_step(servo_step))
    write_stl(os.path.join(out, "servo.stl"), tr / 1000.0)
    print("ee/servo.stl  %d三角形（使うときは sim.launch.py servo_mesh:=true）" % len(tr))


def make_ee(model_dir):
    out = os.path.join(OUT, "ee")
    os.makedirs(out, exist_ok=True)
    vols = load_step(os.path.join(model_dir, "assembly_down.step"))
    names = {t: gmsh.model.getEntityName(d, t).split("/")[-1] for d, t in vols}
    groups = {"slider": [], "mag_jig": [], "magnets": [], "rack_frame": [], "pinion": []}
    for d, t in vols:
        n = names[t]
        key = {"slider_v2": "slider", "mag_jig_v2": "mag_jig", "magnet_x2": "magnets",
               "rack_frame": "rack_frame", "pinion": "pinion"}[n]
        groups[key].append((d, t))
    info = {}
    for key, vs in groups.items():
        tr = triangles(vs)
        lo, hi = bbox(tr)
        info[key] = (lo, hi)
        if key == "pinion":
            c = (lo + hi) / 2
            tr = tr - np.array([c[0], 0.0, c[2]])  # 回転軸（Y方向）を原点に
            info["pinion_axis"] = (c[0], c[2])
        write_stl(os.path.join(out, key + ".stl"), tr / 1000.0)
        print("ee/%s.stl  %d三角形  %s〜%s mm" % (key, len(tr), np.round(lo, 1), np.round(hi, 1)))
    print("ピニオンの軸 (x, z) = (%.2f, %.2f) mm" % info["pinion_axis"])
    return info


def robot_to_ee(p):
    """end_effector_robot.step の座標（+Y が上）→ assembly_down.step の座標（+Z が上）[mm]。
    磁石昇降機構の部品どうしを重ねて求めた（回転は +X まわり 90 度、平行移動 (20, 27.5, -7.7)）"""
    return np.stack([p[..., 0] + 20.0, 27.5 - p[..., 2], p[..., 1] - 7.7], axis=-1)


def make_mount(model_dir, ee_info):
    """end_effector_robot.step から、アームへの取り付け部品を ee/ に出す（ee_link の座標）
    - mount.stl: サーボの台（柱と板）＋ robot_hand 用のアタッチメント（底板と左右の壁）
    - grip_block.stl: グリッパーがはさむブロック
    磁石昇降機構の部品は assembly_down.step と同じ形・位置かを確かめるだけに使う"""
    out = os.path.join(OUT, "ee")
    path = os.path.join(model_dir, "end_effector_robot.step")
    vols = load_step(path)
    mech = {"slider_v2": "slider", "mag_jig_v2": "mag_jig", "rack_frame": "rack_frame", "pinion": "pinion"}
    mount, block = [], []
    for d, t in vols:
        name = gmsh.model.getEntityName(d, t).split("/")[-1]
        b = gmsh.model.getBoundingBox(d, t)
        size = sorted(round(b[i + 3] - b[i], 1) for i in range(3))
        if name in mech:
            tr = robot_to_ee(triangles([(d, t)]))
            lo, hi = bbox(tr)
            olo, ohi = ee_info[mech[name]]
            err = max(np.abs(lo - olo).max(), np.abs(hi - ohi).max())
            print("  %s: assembly_down.step とのずれ %.2f mm" % (name, err))
            assert err < 0.2, "end_effector_robot.step の %s の位置が assembly_down.step と合いません" % name
        elif size == [4.0, 4.0, 10.0]:
            pass  # 磁石
        elif size[0] > 15 and b[1] > 55:
            block.append((d, t))  # グリッパーがはさむブロック（アタッチメントより上にある厚いもの）
        else:
            mount.append((d, t))
    assert len(block) == 1, "グリッパーがはさむブロックが見つかりません"
    for name, vs in (("mount", mount), ("grip_block", block)):
        tr = robot_to_ee(triangles(vs))
        write_stl(os.path.join(out, name + ".stl"), tr / 1000.0)
        lo, hi = bbox(tr)
        print("ee/%s.stl  %d三角形  %s〜%s mm" % (name, len(tr), np.round(lo, 1), np.round(hi, 1)))


# ---------------------------------------------------------------- 駒
def piece_texture(path, char, color, size, font_path):
    """駒の上面テクスチャ。UV は駒の外形の外接長方形 [-L/2..L/2]x[-W/2..W/2] に対応"""
    length, width = size  # mm（X方向=長さ, Y方向=幅）
    px = 512
    img = Image.new("RGB", (px, int(px * length / width)), WOOD)
    if char:
        d = ImageDraw.Draw(img)
        h = img.size[1]
        fs = int(min(px * 0.62, h * 0.5)) if len(char) == 1 else int(px * 0.5)
        font = ImageFont.truetype(font_path, fs)
        # 画像の上 = 駒の先（+X）。文字の頭が駒の先を向くようにする
        bb = d.textbbox((0, 0), char, font=font)
        cx, cy = px / 2, h * 0.56
        d.text((cx - (bb[0] + bb[2]) / 2, cy - (bb[1] + bb[3]) / 2), char, font=font, fill=color)
    img.save(path)


def make_pieces(model_dir, font_path):
    out = os.path.join(OUT, "pieces")
    os.makedirs(out, exist_ok=True)
    dims = {}
    for shape, fname in SHAPES.items():
        load_step(os.path.join(model_dir, fname))
        ents = gmsh.model.getEntities(3)
        # 本体 = 厚さ約2.7mmで外形いっぱいの2つ。磁石穴の中心は直径約3.8mmの円柱2つ
        body, mags = [], []
        for d, t in ents:
            b = gmsh.model.getBoundingBox(d, t)
            sx, sy, sz = b[3] - b[0], b[4] - b[1], b[5] - b[2]
            if sx > 15 and sz > 15:
                body.append((d, t))
            elif abs(sx - 3.8) < 0.3 and abs(sz - 3.8) < 0.3:
                mags.append(((b[2] + b[5]) / 2))
        assert len(body) == 2 and len(mags) == 2, (fname, len(body), mags)
        zc = sum(mags) / 2
        tr = triangles(body)
        # STEP: x=幅, y=厚さ(上), z=長さ（先が -z）  →  X=-(z-zc), Y=-x, Z=y
        new = np.stack([-(tr[..., 2] - zc), -tr[..., 0], tr[..., 1]], axis=-1)
        lo, hi = bbox(new)
        dims[shape] = (lo, hi)
        print("pieces/%s  長さ%.1f 幅%.1f 厚さ%.1f mm  磁石の間隔 %.1f mm" % (
            shape, hi[0] - lo[0], hi[1] - lo[1], hi[2] - lo[2], abs(mags[0] - mags[1])))
        for kind, (shp, front, back) in KINDS.items():
            if shp != shape:
                continue
            for promoted, char in ((False, front), (True, back)):
                if promoted and char is None:
                    continue
                name = "%s%s" % (kind, "_pro" if promoted else "")
                tex = name + ".png"
                piece_texture(os.path.join(out, tex), char, (200, 20, 20) if promoted else (20, 20, 20),
                              (hi[0] - lo[0], hi[1] - lo[1]), font_path)
                # 上から見て、駒の先（+X）が画像の上、+Y（駒の左）が画像の左
                lo_m, hi_m = lo / 1000.0, hi / 1000.0
                write_obj(os.path.join(out, name + ".obj"), new / 1000.0,
                          lambda v, lo=lo_m, hi=hi_m: (
                              1.0 - (v[1] - lo[1]) / (hi[1] - lo[1]), (v[0] - lo[0]) / (hi[0] - lo[0])),
                          name, tex)
    with open(os.path.join(out, "dims.txt"), "w") as f:
        for k, (lo, hi) in dims.items():
            f.write("%s %.4f %.4f %.4f %.4f %.4f %.4f\n" % ((k,) + tuple(lo / 1000) + tuple(hi / 1000)))


# ---------------------------------------------------------------- 盤
def make_board(model_dir):
    out = os.path.join(OUT, "board")
    os.makedirs(out, exist_ok=True)
    # syougiban.stl の寸法: 332.5 x 363.5 x 2 mm、罫線の間隔 35.2 x 38.6 mm、線幅 0.5 mm
    W, H, T = 332.5, 363.5, 2.0      # W: 筋の方向（横）, H: 段の方向（縦）
    PF, PR = 35.2, 38.6
    px_per_mm = 4
    img = Image.new("RGB", (int(W * px_per_mm), int(H * px_per_mm)), (226, 186, 110))
    d = ImageDraw.Draw(img)
    for i in range(10):
        x = (W / 2 + (i - 4.5) * PF) * px_per_mm
        d.line([(x, (H / 2 - 4.5 * PR) * px_per_mm), (x, (H / 2 + 4.5 * PR) * px_per_mm)], fill=(30, 20, 10), width=3)
        y = (H / 2 + (i - 4.5) * PR) * px_per_mm
        d.line([((W / 2 - 4.5 * PF) * px_per_mm, y), ((W / 2 + 4.5 * PF) * px_per_mm, y)], fill=(30, 20, 10), width=3)
    for sx in (-1.5, 1.5):  # 星
        for sy in (-1.5, 1.5):
            cx, cy = (W / 2 + sx * PF) * px_per_mm, (H / 2 + sy * PR) * px_per_mm
            d.ellipse([cx - 6, cy - 6, cx + 6, cy + 6], fill=(30, 20, 10))
    img.save(os.path.join(out, "board.png"))
    # 箱（X=段の方向, Y=筋の方向）。上面にだけ罫線が乗るようにUVを付ける
    hx, hy, t = H / 2000, W / 2000, T / 1000
    c = [(x, y, z) for z in (-t, 0) for y in (-hy, hy) for x in (-hx, hx)]
    quads = [(4, 5, 7, 6), (0, 2, 3, 1), (0, 1, 5, 4), (2, 6, 7, 3), (0, 4, 6, 2), (1, 3, 7, 5)]
    tris = []
    for q in quads:
        tris.append([c[q[0]], c[q[1]], c[q[2]]])
        tris.append([c[q[0]], c[q[2]], c[q[3]]])
    # 画像: 横 = 筋(Y), 縦 = 段(X)
    write_obj(os.path.join(out, "board.obj"), np.array(tris),
              lambda v: ((v[1] + hy) / (2 * hy), (v[0] + hx) / (2 * hx)), "board", "board.png")
    print("board/board.obj  %.1f x %.1f mm" % (W, H))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("model_dir", help="Ctrl-Z リポジトリの cad ディレクトリ")
    ap.add_argument("--font", default="/mnt/c/Windows/Fonts/BIZ-UDMinchoM.ttc", help="駒の文字のフォント")
    ap.add_argument("--servo", default="", help="KRS3300_scale.stp（あれば servo.stl を作る。再配布しないこと）")
    args = ap.parse_args()
    gmsh.initialize()
    info = make_ee(args.model_dir)
    if os.path.isfile(os.path.join(args.model_dir, "end_effector_robot.step")):
        make_mount(args.model_dir, info)
    else:
        print("end_effector_robot.step がないため取り付け部品は既存メッシュを使います")
    if args.servo:
        make_servo(args.servo)
    if all(os.path.exists(os.path.join(args.model_dir, f)) for f in SHAPES.values()):
        if not os.path.exists(args.font):
            sys.exit("フォントが見つかりません: %s（--font で日本語フォントを指定してください）" % args.font)
        make_pieces(args.model_dir, args.font)
    else:
        print("駒の STEP がないので、駒のメッシュは作り直さない（今のものを使う）")
    make_board(args.model_dir)
    gmsh.finalize()


if __name__ == "__main__":
    main()
