# cactus.py —— 仙人掌产出效率最大化（整田连锁，一次收 (W*W)**2）
#
# 机制（游戏内 docs/unlocks/cactus.md）：
#   - 仙人掌尺寸 0-9，种在 Soil 上，平均 1 秒成熟。
#   - 一株仙人掌"有序" <=> 北/东邻居尺寸 >= 自身，南/西邻居 <= 自身，
#     且相邻仙人掌都已成熟。全田有序时收获任意一格会递归收走整块田。
#   - 一次收 n 株得 n**2 个 Items.Cactus，再乘 Unlocks.Cactus 的产量倍率。
#     所以绝不分区收获：整块 W*W 一起收 = (W*W)**2，远大于各分块平方之和。
#
# 策略（两阶段排序 + 多无人机并行）：
#   1) 全田铺满仙人掌，同时把"每条行"排成从左到右非递减。
#   2) 再把"每一列"排成从下到上非递减。经典结论：先排行、再排列不会打乱行，
#      于是全田满足北/东 >= 自身、南/西 <= 自身。
#   3) 确认全田成熟后，父机在 (0,0) harvest() 一次，连锁收走全部 W*W 株。
#
# 排序用双向冒泡：无人机来回扫，每趟不必回到起点，只走 W-1 步；
#   每次相邻 swap 恰好消掉一个逆序，swap 次数 = 逆序数（相邻交换的理论下界）。
#   正常路径下整条线的尺寸只 measure() 一次并缓存进列表，之后纯靠缓存比较；
#   只有读到 None 时才整线补读一次，不会变成逐格等待生长。
#   swap()/move()/plant() 都是 200 ticks，压低这三个动作的次数就是压低每轮耗时。
#
# 并行（Unlocks.Megafarm）：把 W 条线切成 min(max_drones(), W) 段，
#   行任务只在自己行内 swap(East)，列任务只在自己列内 swap(North)，
#   格子互不重叠，没有竞态；父机 wait_for() 全部子机后才进入下一阶段 / 收获。
#   run_once() 返回前子机已全部结束，换产线时 prepare() -> clear() 是安全的。
#   未解锁 Megafarm 时 fleet_size() 返回 1，自动退回单机路径。
#
# 已解锁但刻意不用的功能：
#   - Fertilizer：施肥会感染，收获时一半产量变成 Weird_Substance，净亏一半。
#   - 全程浇水：仙人掌只要 1 秒就熟，而一轮的种植+排序远超过 1 秒，生长被
#     完全掩盖；全场浇水只是多花 W*W 次 200 ticks。只在确实发现某格没熟时
#     才补一桶水（200 ticks 换 2x 生长速度，此时划算）。
#   - Polyculture：companion 只对草/灌木/树/胡萝卜有效，其它作物占格还会
#     破坏"全田都是仙人掌"的连锁，让 n 变小。
#   - Simulation / Timing 只用于离线测试，不改变产量。
#   - 产量倍率由 Unlocks.Cactus 等级决定，交给 AutoUnlock.py 升级；这里用
#     get_cost(Entities.Cactus) 动态读取种植成本，升级后无需改脚本。
#
# 耗材：种仙人掌要 Items.Pumpkin。每轮开头用 get_cost() 检查，不足铺满全场一轮
#   就切到 pumpkin.py 刷到 10k，再 prepare() 切回仙人掌布局；seeds_ok() 仍作为
#   兜底，库存不足时跳过本轮（绝不收半块田）。pumpkin.py 会递归补齐胡萝卜。
# prepare() / run_once() 供 AutoUnlock.py 调用；顶层循环放在 __main__ 里。

import pumpkin

GROW_WAIT_LIMIT = 20000       # pass 轮询上限，防止空格 / 异常导致死等

warned = [False]              # 耗材不足只提示一次

# 耗材自动补给：缺南瓜时切到 pumpkin.py 刷到 10k，再切回最初的脚本。
# "缺少" = 不够铺满全场一轮（cost[item] * W * W）；10k 是补货目标，留出多轮缓冲。
# 依赖单向 pumpkin -> carrots -> hay / woods，不会形成环；水由游戏每 10s 自动补给。
RESTOCK_TO = 10000
RESTOCK_ROUNDS = 400
SUPPLIERS = [
	[Items.Pumpkin, "pumpkin.py", pumpkin],
]
INPUT_ENTITIES = [Entities.Cactus]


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


def parallel(task, W, columns):
	# task(a0, a1, W)：处理 [a0,a1) 号"线"，返回一个可累加的计数
	# columns=False 时这些线是行（阶段 1），True 时是列（阶段 2）。
	n = fleet_size(W)
	if n == 1:
		return task(0, W, W)
	handles = []
	fallback = []
	b = 1
	while b < n:
		a0 = b * W // n
		a1 = (b + 1) * W // n
		# spawn_drone() 让子机出生在父机当前位置：父机先走到该线的起点，
		# 子机就直接在自己的行/列开工，不必再从远处赶路（按机数放大）
		if columns:
			go_to(a0, 0)
		else:
			go_to(0, a0)
		d = spawn_drone(task, a0, a1, W)
		if d == None:
			fallback.append([a0, a1])   # 无人机已满，这一轮父机自己补跑
		else:
			handles.append(d)
		b = b + 1
	total = task(0, W // n, W)
	for f in fallback:
		total = total + task(f[0], f[1], W)
	for d in handles:
		total = total + wait_for(d)
	return total


def wait_grown():
	# 无人机已在目标格；返回该格是否成熟。已成熟时零成本。
	if can_harvest():
		return True
	if num_items(Items.Water) > 0:
		use_item(Items.Water)           # 1 桶 = 0.25 水位 = 2x 生长速度
	n = 0
	while can_harvest() == False and n < GROW_WAIT_LIMIT:
		pass
		n = n + 1
	return can_harvest()


def reread_line(W, vals, back_dir):
	# 兜底：若某个版本的 measure() 对未成熟仙人掌返回 None，绝不能在种植时
	# 逐格等待（那会把 W*W 次生长等待串成一整轮）。整条线种完后从末端走回
	# 起点统一补读，一条线只等一次，且各线由各台无人机并行等待。
	# 进来时无人机在末端 W-1，出去时停在起点 0。
	k = W - 1
	while k >= 0:
		if wait_grown() == False:
			return False
		v = measure()
		if v == None:
			return False
		vals[k] = v
		if k > 0:
			move(back_dir)
		k = k - 1
	return True


def sort_line(W, vals, fwd_dir, back_dir, start_at_end):
	# 双向冒泡：vals[i] 是"沿 fwd_dir 第 i 格"的尺寸，目标非递减。
	# 无人机已在端点（start_at_end=True 表示在 i=W-1），第一趟朝反方向扫，
	# 每趟结束正好停在下一趟的起点，省掉回退移动。
	# swap() 只在场内相邻格之间进行，绝不跨世界边界。
	fwd = not start_at_end
	p = 0
	while p < W:
		changed = False
		if fwd:
			i = 0
			while i < W - 1:
				if vals[i] > vals[i + 1]:
					if swap(fwd_dir) == False:
						return False
					t = vals[i]
					vals[i] = vals[i + 1]
					vals[i + 1] = t
					changed = True
				move(fwd_dir)
				i = i + 1
		else:
			k = 0
			while k < W - 1:
				i = W - 2 - k
				if vals[i] > vals[i + 1]:
					if swap(back_dir) == False:
						return False
					t = vals[i]
					vals[i] = vals[i + 1]
					vals[i + 1] = t
					changed = True
				move(back_dir)
				k = k + 1
		if changed == False:
			break
		fwd = not fwd
		p = p + 1
	return True


def plant_band(y0, y1, W):
	# 阶段 1：铺满 [y0,y1) 行，顺便读尺寸并把每一行排好序
	count = 0
	y = y0
	while y < y1:
		go_to(0, y)
		vals = []
		bad = False
		missing = False
		x = 0
		while x < W:
			# 上一轮收获后地面仍是 Soil，不用再 till()；till() 在 Soil 上
			# 反而会翻回 Grassland，所以必须先判断。
			if get_ground_type() != Grounds.Soil:
				till()
			e = get_entity_type()
			if e == Entities.Cactus:
				pass                    # 上轮残留，直接复用，不浪费种子
			else:
				if e != None:
					harvest()
				if plant(Entities.Cactus) == False:
					bad = True
			v = measure()
			if v == None:
				missing = True
				v = 0                  # 占位，稍后整条线统一补读
			vals.append(v)
			count = count + 1
			if x < W - 1:
				move(East)
			x = x + 1
		# 此时无人机停在该行最东端，正好从末端开始反向冒泡
		at_end = True
		if bad == False and missing:
			if reread_line(W, vals, West) == False:
				bad = True
			at_end = False             # 补读后无人机停在起点
		if bad == False:
			if sort_line(W, vals, East, West, at_end) == False:
				bad = True
		if bad:
			return -1000000            # 让父机一眼看出本轮作废
		y = y + 1
	return count


def sort_cols_band(x0, x1, W):
	# 阶段 2：把 [x0,x1) 列排成从南到北非递减；行在此之前已各自有序，
	# 列排序不会打乱行（两个逐元素有序的等长序列，各自排序后仍逐元素有序）。
	count = 0
	x = x0
	while x < x1:
		go_to(x, 0)
		vals = []
		bad = False
		missing = False
		y = 0
		while y < W:
			v = measure()
			if v == None:
				missing = True
				v = 0                  # 占位，稍后整条线统一补读
			vals.append(v)
			if y < W - 1:
				move(North)
			y = y + 1
		at_end = True
		if bad == False and missing:
			if reread_line(W, vals, South) == False:
				bad = True
			at_end = False
		if bad == False:
			if sort_line(W, vals, North, South, at_end) == False:
				bad = True
		if bad:
			return -1000000
		# 连锁收获要求"所有相邻仙人掌都成熟"，逐格确认；正常情况下
		# 种植+排序早已超过 1 秒生长时间，这里只是零成本检查。
		go_to(x, 0)
		y = 0
		while y < W:
			if wait_grown() == False:
				return -1000000
			if y < W - 1:
				move(North)
			y = y + 1
		count = count + 1
		x = x + 1
	return count


def seeds_ok(W):
	# 用 Unlocks.Costs 动态读种植成本：Cactus 升级涨价后也自动适配
	cost = get_cost(Entities.Cactus)
	for item in cost:
		if num_items(item) < cost[item] * W * W:
			return False
	return True


def restock(item, name, mod):
	# 切到耗材产线刷到 10k，再切回最初的脚本：prepare() -> clear() 重建布局、销毁子机
	if num_items(item) >= RESTOCK_TO:
		return
	quick_print("cactus.py: low on", item, "->", name, "until", RESTOCK_TO)
	mod.prepare()
	r = 0
	while num_items(item) < RESTOCK_TO and r < RESTOCK_ROUNDS:
		mod.run_once()
		r = r + 1
	quick_print("cactus.py: back from", name, item, num_items(item))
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
	warned[0] = False


def run_once():
	ensure_supplies()
	W = get_world_size()
	if seeds_ok(W) == False:
		if warned[0] == False:
			quick_print("cactus: not enough seeds for a full field, farm more pumpkins")
			warned[0] = True
		return
	warned[0] = False

	# 阶段 1：并行铺满 + 排好每一行
	if parallel(plant_band, W, False) != W * W:
		quick_print("cactus: field incomplete, skipping harvest (wait for seeds)")
		return

	# 阶段 2：并行排好每一列，并确认全田成熟
	if parallel(sort_cols_band, W, True) != W:
		quick_print("cactus: sorting incomplete, skipping harvest")
		return

	# 父机独占收获：整块田已行列有序，一次 harvest() 连锁收走 W*W 株
	before = num_items(Items.Cactus)
	go_to(0, 0)
	harvest()
	after = num_items(Items.Cactus)
	if after - before < W * W:
		quick_print("cactus: WARNING chain harvest missed part of the field")
	quick_print("cactus +", after - before, "total", after, "field", W, "x", W)


if __name__ == "__main__":
	prepare()
	while True:
		run_once()
