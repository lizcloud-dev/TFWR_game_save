# sunflower.py —— 仙人掌产出效率最大化（只使用本存档已解锁的功能）
#
# 每一轮：W*W 格全部种满仙人掌 -> 整田按尺寸排好序 -> 一次 harvest() 连锁收走
# 全部 n=W*W 株，得到 n**2（再乘 Cactus 等级倍率）的 Items.Cactus。
# 因为收益是 n**2，漏掉任何一格都不划算，所以必须全田一次收完。
#
# 已用上的解锁：
#   Expand_6      -> 全程用 get_world_size() 取最大边长；绝不调用 set_world_size()
#                    （它只能缩小农场，缩小会按 W**4 损失连锁产量）。
#   Cactus_2      -> plant / measure() / measure(dir) / swap(dir)。
#   Watering_6    -> 水位补到 0.75（4x 生长），只在低于阈值时补 1~3 桶，避免浪费。
#   Sunflowers    -> 单独一轮向日葵：按花瓣 15->7 递减收获，前 W*W-10 株拿 8x 能量；
#                    Power 让所有动作再快 2 倍。能量低于两轮用量时自动补能。
#   Megafarm      -> spawn_drone() 按列/行分片并行播种与两维冒泡排序，
#                    wait_for() 做阶段屏障；stride = 机数，覆盖全部行列且互不重叠。
#   Timing        -> get_time() 统计每轮耗时，并按实测耗电量自适应补能阈值。
#   Costs         -> get_cost() 动态计算种子消耗，避免 plant() 失败留下空格。
#   Import        -> 南瓜/胡萝卜不足时切到 pumpkin.py / carrots.py 刷到 10k，再切回来。
#   Debug_2       -> set_execution_speed(0) 恢复最高执行速度。
#   Lists / Dicts / Functions / Variables / Operators / Loops / Senses / Utilities
#                    作为实现基础。
#
# 刻意不用的解锁：
#   Fertilizer_4  -> 感染使收获的一半变成 Weird_Substance 且清空水位，治愈还要额外
#                    W*W 次 use_item，净效率反而更低。
#   Polyculture   -> 伴生加成只对草/灌木/树/胡萝卜生效，对仙人掌无效。
#   Simulation    -> 只是离线测试，运行时不改变真实农场。
#   Hats          -> 仙人掌/向日葵帽子是外观，没有产量加成。
#
# 排序依据 docs/unlocks/cactus.md：北/东邻居 >= 自身，南/西邻居 <= 自身。
# 先按列(North)冒泡、再按行(East)冒泡；"行已排序时再排各列不会打乱行"（反之亦然）。
# 每轮冒泡都是相邻 swap()，W 轮内必然收敛，无交换时提前退出。
# 边界不比较、不 swap()：跨界只用于 move() 绕回起点，符合 swap 不跨边界的限制。

import carrots
import pumpkin

WATER_MIN = 0.75
WATER_RESERVE = 20
GROW_BOUND = 3.0          # 4x 水位下足够所有仙人掌成熟的保守秒数

# 耗材自动补给：向日葵要胡萝卜、仙人掌要南瓜；缺哪个就切到对应产线刷到 10k，
# 再 prepare() 切回本脚本。"缺少" = 不够铺满全场一轮（cost[item] * W * W）。
# 依赖单向 carrots / pumpkin -> hay / woods，不会形成环；水由游戏每 10s 自动补给。
RESTOCK_TO = 10000
RESTOCK_ROUNDS = 400
SUPPLIERS = [
	[Items.Carrot, "carrots.py", carrots],
	[Items.Pumpkin, "pumpkin.py", pumpkin],
]
INPUT_ENTITIES = [Entities.Sunflower, Entities.Cactus]

power_use = [0]          # 上一轮仙人掌循环实测消耗的能量
warned = [False]         # 耗材不足只提示一次


def can_afford(entity, W):
	cost = get_cost(entity)
	for item in cost:
		if num_items(item) < cost[item] * W * W:
			return False
	return True


def fleet_size(W):
	if num_unlocked(Unlocks.Megafarm) == 0:
		return 1
	n = max_drones()
	if n > W:
		n = W
	if n < 1:
		n = 1
	return n


def power_low():
	return power_use[0] * 2 + 30


def go_to(tx, ty):
	# 环绕网格上的最短走位，减少昂贵的 move() 次数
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


def keep_wet():
	if num_items(Items.Water) <= WATER_RESERVE:
		return
	w = get_water()
	if w >= WATER_MIN:
		return
	if w < 0.25:
		use_item(Items.Water, 3)
	elif w < 0.5:
		use_item(Items.Water, 2)
	else:
		use_item(Items.Water)


# ---------------------------------------------------------------------------
# 并行骨架：父机在连续位置 spawn，子机各拿一个 start，按 stride=机数跨行/列作业。
# ---------------------------------------------------------------------------
def parallel_columns(task, W, n):
	handles = []
	fallback = []
	for b in range(n - 1):
		d = spawn_drone(task, b, n, W)
		if d == None:
			fallback.append(b)
		else:
			handles.append(d)
		move(East)
	task(n - 1, n, W)
	for b in fallback:
		task(b, n, W)
	for d in handles:
		wait_for(d)


def parallel_rows(task, W, n):
	handles = []
	fallback = []
	for b in range(n - 1):
		d = spawn_drone(task, b, n, W)
		if d == None:
			fallback.append(b)
		else:
			handles.append(d)
		move(North)
	task(n - 1, n, W)
	for b in fallback:
		task(b, n, W)
	for d in handles:
		wait_for(d)


# ---------------------------------------------------------------------------
# 仙人掌：播种 -> 列排序 -> 行排序 -> 等成熟 -> 一次连锁收获
# ---------------------------------------------------------------------------
def cactus_tile():
	if get_ground_type() != Grounds.Soil:
		till()
	keep_wet()
	e = get_entity_type()
	if e != None and e != Entities.Cactus:
		harvest()
	if get_entity_type() == None:
		if plant(Entities.Cactus) == False and warned[0] == False:
			quick_print("cactus: plant failed; check pumpkin stock")
			warned[0] = True


def plant_cactus_column(start, stride, W):
	x = start
	while x < W:
		go_to(x, 0)
		for y in range(W):
			cactus_tile()
			move(North)
		x = x + stride
		if x < W:
			for i in range(stride):
				move(East)


def sort_line(direction, W):
	# 把较大的尺寸往 North / East 推；每轮 W 次 move 恰好绕回本行/列起点
	for i in range(W - 1):
		swapped = False
		for j in range(W - 1):
			neighbor = measure(direction)
			if neighbor != None and measure() > neighbor:
				swap(direction)
				swapped = True
			move(direction)
		move(direction)
		if not swapped:
			break


def sort_cols(start, stride, W):
	x = start
	while x < W:
		go_to(x, 0)
		sort_line(North, W)
		x = x + stride
		if x < W:
			for i in range(stride):
				move(East)


def sort_rows(start, stride, W):
	y = start
	while y < W:
		go_to(0, y)
		sort_line(East, W)
		y = y + stride
		if y < W:
			for i in range(stride):
				move(North)


def wait_until_grown(W, entity):
	scans = 0
	while scans < 40:
		ready = True
		go_to(0, 0)
		for y in range(W):
			for i in range(W):
				if get_entity_type() != entity or not can_harvest():
					ready = False
				if i < W - 1:
					if y % 2 == 0:
						move(East)
					else:
						move(West)
			if y < W - 1:
				move(North)
		if ready:
			return True
		scans = scans + 1
	return False


def cactus_round(W):
	n = fleet_size(W)
	parallel_columns(plant_cactus_column, W, n)
	t_plant = get_time()
	parallel_columns(sort_cols, W, n)
	parallel_rows(sort_rows, W, n)
	# 两轮冒泡的移动量约 W**3/n 次，正常边长下这段时间早已够长熟；
	# 只有极小/多机的快速布局才需要额外的整田成熟度扫描。
	if get_time() - t_plant < GROW_BOUND:
		if wait_until_grown(W, Entities.Cactus) == False:
			quick_print("cactus: field not ready, replanting")
			return False
	go_to(0, 0)
	harvest()
	return True


# ---------------------------------------------------------------------------
# 向日葵 / Power：整田种植 -> 按花瓣数严格递减收获 -> 8x 能量
# 必须先收当前花瓣最多的，否则这一次和下一次都拿不到 8x；场上需保持 >=10 株。
# ---------------------------------------------------------------------------
def sunflower_tile():
	if get_ground_type() != Grounds.Soil:
		till()
	keep_wet()
	e = get_entity_type()
	if e != None and e != Entities.Sunflower:
		harvest()
	if get_entity_type() == None:
		plant(Entities.Sunflower)


def plant_sunflower_column(start, stride, W):
	x = start
	while x < W:
		go_to(x, 0)
		for y in range(W):
			sunflower_tile()
			move(North)
		x = x + stride
		if x < W:
			for i in range(stride):
				move(East)


def collect_petals(W):
	buckets = []
	for i in range(9):
		buckets.append([])
	go_to(0, 0)
	for y in range(W):
		for i in range(W):
			if y % 2 == 0:
				x = i
			else:
				x = W - 1 - i
			if get_entity_type() == Entities.Sunflower and can_harvest():
				p = measure()
				if p >= 7 and p <= 15:
					buckets[p - 7].append(y * W + x)
			if i < W - 1:
				if y % 2 == 0:
					move(East)
				else:
					move(West)
		if y < W - 1:
			move(North)
	return buckets


def power_phase(W):
	if num_unlocked(Unlocks.Sunflowers) == 0:
		return
	if not can_afford(Entities.Sunflower, W):
		ensure_supplies()
		if not can_afford(Entities.Sunflower, W):
			return
	parallel_columns(plant_sunflower_column, W, fleet_size(W))
	if wait_until_grown(W, Entities.Sunflower) == False:
		quick_print("power: sunflowers did not mature")
		return
	buckets = collect_petals(W)
	# 15 -> 7：每次收的都是"剩余花朵里花瓣最多"的，因此每株都能吃 8x 加成
	for p in range(15, 6, -1):
		for pos in buckets[p - 7]:
			x = pos % W
			y = pos // W
			go_to(x, y)
			if get_entity_type() == Entities.Sunflower and can_harvest():
				harvest()


# ---------------------------------------------------------------------------
# 耗材自动补给：缺料时切到对应产线刷到 10k，再切回最初的脚本。
# carrots.py / pumpkin.py 都提供 prepare()/run_once()，且会递归补齐自己的耗材；
# import 时不会跑它们自己的无限循环（都放在 __main__ 里）。
# ---------------------------------------------------------------------------
def restock(item, name, mod):
	# prepare() -> clear() 重建布局并销毁子机；补完必须切回本脚本
	if num_items(item) >= RESTOCK_TO:
		return
	quick_print("sunflower.py: low on", item, "->", name, "until", RESTOCK_TO)
	mod.prepare()
	r = 0
	while num_items(item) < RESTOCK_TO and r < RESTOCK_ROUNDS:
		mod.run_once()
		r = r + 1
	quick_print("sunflower.py: back from", name, item, num_items(item))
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
	clear()
	if num_unlocked(Unlocks.Debug_2) > 0:
		set_execution_speed(0)
	warned[0] = False


def run_once():
	# 与其它产线一致：prepare() + run_once() 可被别的脚本按目标库存调用
	ensure_supplies()
	W = get_world_size()
	if num_unlocked(Unlocks.Sunflowers) > 0 and num_items(Items.Power) < power_low():
		power_phase(W)
	if not can_afford(Entities.Cactus, W):
		quick_print("sunflower.py: cactus seeds still short; retrying")
		return
	t0 = get_time()
	p0 = num_items(Items.Power)
	before = num_items(Items.Cactus)
	ok = cactus_round(W)
	after = num_items(Items.Cactus)
	p1 = num_items(Items.Power)
	if p0 > p1:
		power_use[0] = p0 - p1
	if ok:
		quick_print("cactus +", after - before, "total", after,
			"power", p1, "sec", get_time() - t0)


def main():
	prepare()
	W = get_world_size()
	quick_print("cactus max: world", W, "drones", fleet_size(W),
		"cactus_lv", num_unlocked(Unlocks.Cactus))
	while True:
		run_once()


if __name__ == "__main__":
	main()
