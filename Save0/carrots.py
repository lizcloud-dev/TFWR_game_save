# carrots.py —— 多无人机胡萝卜全量产出：整块地只种胡萝卜，不再为耗材保留产能
#
# 与上一版的区别：
#   - 删掉 hay / wood 供给区、随库存动态调整的列布局、种植单价 / 缺口计算、
#     以及供给区的额外巡逻。全场 W*W 格全部用于胡萝卜，不为耗材牺牲地块。
#   - 耗材改由本脚本自动补给：每轮开头用 get_cost() 检查 hay / wood，
#     不足铺满全场一轮就切到 hay.py / woods.py 刷到 10k，再 prepare() 切回来。
#
# 单格处理（无人机已在该格）：
#   - 翻成 Soil，防止 Grassland 自动长草把补种位置占掉；
#   - 浇水把生长速度线性提到最高 5x；存水见底时暂停，等每 10s 自动补水；
#   - 成熟就收并立刻补种，未成熟一律留着（不对未成熟作物 harvest()，避免摧毁）；
#   - 其它残留作物 / 旧布局一律清掉。
#   - 不施肥：感染会让收获时一半产量变 Weird_Substance，对胡萝卜是净亏损。
#
# ---------------------------------------------------------------------------
# 巨型农场（Unlocks.Megafarm）：按行切成 min(max_drones(), W) 段并行作业。
#   - 父机跑第 0 段，其余用 spawn_drone() 并行；每台机只碰自己行段的格子，
#     水位逐格读取，不会互相冲掉；plant() 原子扣共享库存，缺料就留空。
#   - 子机内存互不共享；本脚本没有每轮变化的状态，所以没有参数需要下发，
#     parallel() 里的 p 只是用来对齐其它三个产线脚本的签名。
#   - 子机 return 的值由 wait_for() 取回；run_once() 返回前等齐全部子机，
#     保证 AutoUnlock.py 换产线时 prepare() -> clear() 不会误杀仍在工作的子机。
#   - 段内蛇形走位；父机先走到段首再 spawn_drone()，子机就出生在自己的行段，几乎零赶路。
#   - 未解锁 Megafarm 时 fleet_size() 返回 1，自动退回单无人机路径。
# 这组 fleet_size()/parallel()/walk_band() 在四个产线脚本里各存一份，
# 故意不抽公共模块：避免 import 顺序 / 循环导入影响 AutoUnlock.py。
# ---------------------------------------------------------------------------
# 耗材自动补给（六个产线脚本各存一份同样的写法，理由同上）：
#   - 依赖单向：hay / woods -> carrots -> pumpkin -> cactus / sunflower。
#     补货产线自己的 run_once() 会递归补齐它的耗材，不会形成环。
#   - "缺少" = 库存不够铺满全场一轮（cost[item] * W * W）；补货目标固定 10k，
#     留出若干轮缓冲，避免每轮都来回清场。
#   - 水 / 肥料由游戏每 10s 自动补给，没有产线能刷，故不在 SUPPLIERS 里。
# ---------------------------------------------------------------------------

import hay
import woods

WATER_MIN = 0.75
WATER_RESERVE = 30      # 存水低于此值暂停浇水，等每 10s 的自动补水

RESTOCK_TO = 10000        # 缺料时把该耗材刷到这个库存
RESTOCK_ROUNDS = 400      # 单次补货最多跑多少轮，防止刷不到 10k 时死等

SUPPLIERS = [
	[Items.Hay, "hay.py", hay],
	[Items.Wood, "woods.py", woods],
]
INPUT_ENTITIES = [Entities.Carrot]   # 本产线会 plant() 的实体，用 get_cost() 读耗材


def go_to(tx, ty):
	# 环绕网格上的最短走位：东/西、南/北各取较近的一侧，最多 W 步；
	# 原来只向东/北最多 2*(W-1) 步。多无人机时每台机每轮都要赶回自己的行段，
	# 这段赶路按机数放大，所以逐一改成双向走位（与 sunflower.py 一致）。
	W = get_world_size()
	dx = (tx - get_pos_x()) % W
	if dx <= W // 2:
		for i in range(dx):
			move(East)
	else:
		for i in range(W - dx):
			move(West)
	dy = (ty - get_pos_y()) % W
	if dy <= W // 2:
		for i in range(dy):
			move(North)
	else:
		for i in range(W - dy):
			move(South)


def fleet_size(W):
	if num_unlocked(Unlocks.Megafarm) == 0:
		return 1
	n = max_drones()
	if n > W:
		n = W
	if n < 1:
		n = 1
	return n


def parallel(task, W, p):
	# task(y0, y1, W, p)：跑 [y0,y1) 行，返回可累加的数值
	n = fleet_size(W)
	if n == 1:
		return task(0, W, W, p)
	handles = []
	fallback = []
	b = 1
	while b < n:
		y0 = b * W // n
		y1 = (b + 1) * W // n
		# spawn_drone() 让子机出生在父机当前位置：父机先走到段首，子机就直接
		# 在自己的行段开工，不必再从远处赶路（这段赶路会按无人机数量放大）
		go_to(0, y0)
		d = spawn_drone(task, y0, y1, W, p)
		if d == None:
			fallback.append([y0, y1])   # 已达上限：这一轮父机自己补跑
		else:
			handles.append(d)
		b = b + 1
	# 父机不空等，先跑第 0 段；子机的返回值最后统一累加
	total = task(0, W // n, W, p)
	for f in fallback:
		total = total + task(f[0], f[1], W, p)
	for d in handles:
		total = total + wait_for(d)
	return total


def walk_band(x0, x1, y0, y1):
	# 蛇形走完 [x0,x1) x [y0,y1)，每格调用 carrot_tile(x, y)
	first = x0
	if y0 % 2 != 0:
		first = x1 - 1
	go_to(first, y0)
	for y in range(y0, y1):
		for i in range(x1 - x0):
			if y % 2 == 0:
				x = x0 + i
				step = East
			else:
				x = x1 - 1 - i
				step = West
			carrot_tile(x, y)
			if i < x1 - x0 - 1:
				move(step)
		if y < y1 - 1:
			move(North)


def set_ground(want):
	# till() 在 Soil / Grassland 之间切换；先翻地再处理作物，避免草地自动长草占位
	if get_ground_type() != want:
		till()


def keep_wet():
	if get_water() < WATER_MIN and num_items(Items.Water) > WATER_RESERVE:
		use_item(Items.Water)


def carrot_tile(x, y):
	set_ground(Grounds.Soil)
	keep_wet()
	e = get_entity_type()
	if e == Entities.Carrot:
		if can_harvest():
			harvest()          # 收胡萝卜；未成熟就留着继续长，不摧毁
	elif e != None:
		harvest()              # 清掉草 / 树 / 灌木等旧布局残留
	if get_entity_type() == None:
		plant(Entities.Carrot)  # 耗材不足会返回 False -> 留空，下一轮再试，不透支


def carrot_band(y0, y1, W, p):
	# 全场只有一种作物，没有每轮变化的状态需要下发；p 仅为对齐 parallel 的签名
	walk_band(0, W, y0, y1)
	return 0


def restock(item, name, mod):
	# 切到耗材产线刷到 10k，再切回最初的脚本：prepare() -> clear() 重建布局、销毁子机
	if num_items(item) >= RESTOCK_TO:
		return
	quick_print("carrots.py: low on", item, "->", name, "until", RESTOCK_TO)
	mod.prepare()
	r = 0
	while num_items(item) < RESTOCK_TO and r < RESTOCK_ROUNDS:
		mod.run_once()
		r = r + 1
	quick_print("carrots.py: back from", name, item, num_items(item))
	prepare()


def ensure_supplies():
	# 每轮开头调用；用 get_cost() 动态读种植成本，升级涨价 / 扩地都自动适配
	W = get_world_size()
	for entity in INPUT_ENTITIES:
		cost = get_cost(entity)
		for item in cost:
			if num_items(item) >= cost[item] * W * W:
				continue
			for s in SUPPLIERS:
				if s[0] == item:
					restock(item, s[1], s[2])
					break


def prepare():
	clear()   # 清掉旧布局/迷宫并回到 (0,0)，不影响物品库存；同时销毁所有子机


def run_once():
	ensure_supplies()
	W = get_world_size()
	parallel(carrot_band, W, [0])


if __name__ == "__main__":
	prepare()
	while True:
		run_once()
