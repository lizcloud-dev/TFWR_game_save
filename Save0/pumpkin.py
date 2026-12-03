# pumpkin.py —— 多无人机南瓜产量最大化
#
# 机制（游戏内 docs/unlocks/pumpkins.md）：
#   - 南瓜种在 Soil 上；方形区域内所有南瓜都完全成熟时，会自动合并成 1 个巨型南瓜。
#   - 1x1~5x5 产量是 n^3，n>=6 时是 6*n^2：6x6 = 216（再乘南瓜升级倍率），
#     n>=6 后单位面积产量恒为 6，整块田连成唯一一个巨型南瓜依然是最优解。
#   - 每株南瓜成熟时有 20% 概率变成 Dead_Pumpkin，它既不能收获，也会阻止合并；
#     在枯萎南瓜上直接 plant() 会自动把它移除，不必先 harvest()。
#
# 策略：整块地只种南瓜，全程绝不提前收获。每轮蛇形扫描一遍全田：
#   空格 / 枯萎格 -> 翻土、浇水、补种；
#   其它残留     -> harvest() 清掉再种；
#   活南瓜       -> 不管成熟与否一律留着（重种会重置生长，收获会拆散巨型南瓜）。
# 当全田 W*W 格都是"成熟且存活"的南瓜时合并已完成，此时才 harvest() 一次收走整块。
# 收获后田会清空，下一轮扫描自动重新播种，如此循环。
#
# 加速：水位 0.75 约等于 4 倍生长速度，只在播种/补种时浇到该水位；
# 成熟南瓜不再动它，避免每轮扫描都为每格多花一次 200 ticks 的浇水动作。
# 绝不施肥：施肥会让作物感染，收获时一半产量变成 Weird_Substance，是净亏损。
#
# 耗材（种植消耗胡萝卜）由本脚本自动补给：每轮开头用 get_cost() 检查胡萝卜，
# 不足铺满全场一轮就切到 carrots.py 刷到 10k，再 prepare() 切回南瓜布局。
# prepare() / run_once() 供 AutoUnlock.py 按目标库存调用，一次只扫一轮。
#
# ---------------------------------------------------------------------------
# 巨型农场（Unlocks.Megafarm）：按行切成 min(max_drones(), W) 段并行播种 / 计数。
#   - 并行播种让全田南瓜几乎同一刻成熟，比单机逐格种更容易连成唯一巨型南瓜。
#   - 子机内存互不共享：每台子机用 wait_for() 把自己的"成熟存活格数"返回，
#     父机累加成全田计数，再独占执行 measure() / harvest() / clear_field()。
#     收获只能由父机做，避免两台机同时收同一块巨型南瓜。
#   - run_once() 返回前等待全部子机，保证换产线时 prepare() -> clear() 安全。
#   - 每台机只碰自己行段的格子；水位逐格读取，胡萝卜种子由 plant() 原子扣除。
#   - 段内蛇形走位；父机先走到段首再 spawn_drone()，子机就出生在自己的行段，几乎零赶路。
#   - 未解锁 Megafarm 时自动退回原来的单无人机路径。
# ---------------------------------------------------------------------------

import carrots

WATER_MIN = 0.75
READY_LIMIT = 2          # measure() 不可用时，连续 2 轮"全格成熟"才收

MERGE_UNKNOWN = 0        # measure() 不返回南瓜 ID，退回全格成熟判据
MERGE_OK = 1             # 已确认整块田属于同一个巨型南瓜
MERGE_SPLIT = 2          # ID 有效但还没连成整块

log = [0]                # log[0]: 耗材不足提示是否已打印
ready = [0]              # ready[0]: 连续"全格成熟"轮数，跨 run_once() 保存
quiet_log = [False]      # 子机不打印耗材不足提示，避免刷屏
acc = [0]                # 当前行段里的"成熟且存活"格数，每台机各有一份

# 耗材自动补给：缺胡萝卜时切到 carrots.py 刷到 10k，再 prepare() 切回南瓜布局。
# "缺少" = 不够铺满全场一轮（cost[item] * W * W）；10k 是补货目标，留出多轮缓冲。
# carrots.py 自己的 run_once() 会递归补足 hay / wood，依赖单向，不会形成环。
# 水由游戏每 10s 自动补给，没有产线能刷，不在 SUPPLIERS 里。
RESTOCK_TO = 10000
RESTOCK_ROUNDS = 400
SUPPLIERS = [
	[Items.Carrot, "carrots.py", carrots],
]
INPUT_ENTITIES = [Entities.Pumpkin]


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
			fallback.append([y0, y1])
		else:
			handles.append(d)
		b = b + 1
	total = task(0, W // n, W, p)
	for f in fallback:
		total = total + task(f[0], f[1], W, p)
	for d in handles:
		total = total + wait_for(d)
	return total


def walk_band(x0, x1, y0, y1):
	# 蛇形走完 [x0,x1) x [y0,y1)，每格调用 work_tile(x, y)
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
			work_tile(x, y)
			if i < x1 - x0 - 1:
				move(step)
		if y < y1 - 1:
			move(North)


def keep_wet():
	# 1 桶水 +0.25；最多 4 桶，避免水耗尽或 use_item 失败时空转
	i = 0
	while get_water() < WATER_MIN and i < 4 and num_items(Items.Water) > 0:
		if use_item(Items.Water) == False:
			i = 4
		i = i + 1


def visit_tile(quiet):
	# 无人机已在该格；返回 True 当且仅当该格是"成熟且存活的南瓜"
	e = get_entity_type()
	if e == Entities.Pumpkin:
		return can_harvest()

	if get_ground_type() != Grounds.Soil:
		till()
	if e != None and e != Entities.Dead_Pumpkin:
		harvest()          # 清掉旧脚本留下的草 / 树 / 胡萝卜等
	keep_wet()
	# 枯萎南瓜会被 plant() 自动移除，无需先 harvest()，省一次动作
	if plant(Entities.Pumpkin) == False:
		if e == Entities.Dead_Pumpkin:
			harvest()      # 兜底：某些版本需要先清掉枯萎南瓜
		if quiet == False and log[0] == 0:
			quick_print("pumpkin: plant failed (need carrots), retrying")
			log[0] = 1
	return False


def work_tile(x, y):
	if visit_tile(quiet_log[0]):
		acc[0] = acc[0] + 1


def band_task(y0, y1, W, p):
	quiet_log[0] = y0 != 0   # 只有父机的第 0 段打印耗材不足提示
	acc[0] = 0
	walk_band(0, W, y0, y1)
	return acc[0]


def step_along_row(W, y, i):
	# 蛇形：偶数行向东、奇数行向西，每格只走 1 步（clear_field 用）
	if i < W - 1:
		if y % 2 == 0:
			move(East)
		else:
			move(West)


def merge_status(W):
	# 有些版本 measure() 在南瓜上返回该巨型南瓜的 ID：同一巨型南瓜覆盖的
	# 每格 ID 相同。比较 (0,0) 与对角 (W-1,W-1) 即可判断是否已覆盖整块田。
	# 只用无参数 measure()：measure(方向) 属于 Cactus 科技，当前存档未解锁。
	# 返回 None 的版本则退回"全格成熟"判据。
	go_to(0, 0)
	a = measure()
	if a == None:
		return MERGE_UNKNOWN
	move(South)               # (0,0) -> (0,W-1)，越过边界会环绕
	move(West)                # -> (W-1,W-1)，只花 2 步就到对角
	b = measure()
	if b == None:
		return MERGE_UNKNOWN
	if get_entity_type() != Entities.Pumpkin or can_harvest() == False:
		return MERGE_SPLIT
	if a == b:
		return MERGE_OK
	return MERGE_SPLIT


def clear_field(W):
	# 兜底：全格成熟却没连成整块时，收掉残留方块，保证下一轮从空田重新铺满
	go_to(0, 0)
	for y in range(W):
		for i in range(W):
			if get_entity_type() != None:
				harvest()
			step_along_row(W, y, i)
		move(North)


def restock(item, name, mod):
	# 切到耗材产线刷到 10k，再切回最初的脚本：prepare() -> clear() 重建布局、销毁子机
	if num_items(item) >= RESTOCK_TO:
		return
	quick_print("pumpkin.py: low on", item, "->", name, "until", RESTOCK_TO)
	mod.prepare()
	r = 0
	while num_items(item) < RESTOCK_TO and r < RESTOCK_ROUNDS:
		mod.run_once()
		r = r + 1
	quick_print("pumpkin.py: back from", name, item, num_items(item))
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
	clear()                  # 清掉旧布局/作物并回到 (0,0)，水位会保留
	ready[0] = 0
	log[0] = 0


def run_once():
	# 一次只扫一遍全田；达到合并条件才 harvest()，否则留到下一轮继续长
	ensure_supplies()
	W = get_world_size()
	good = parallel(band_task, W, [0])
	if good == W * W:
		ready[0] = ready[0] + 1
		# 所有子机此时已 wait_for 完毕，下面的 measure / harvest 由父机独占
		status = merge_status(W)
		# ID 确认合并就立刻收；否则连续 READY_LIMIT 轮全格成熟也收，
		# 避免 measure() 行为异常时永远等下去
		if status == MERGE_OK or ready[0] >= READY_LIMIT:
			before = num_items(Items.Pumpkin)
			go_to(0, 0)
			harvest()                # 一次收走整个巨型南瓜
			after = num_items(Items.Pumpkin)
			if status == MERGE_SPLIT:
				clear_field(W)       # 只收掉了一小块，清干净再重新铺满
			quick_print("pumpkin +", after - before, "total", after, "merge", status)
			ready[0] = 0
	else:
		ready[0] = 0


if __name__ == "__main__":
	prepare()
	while True:
		run_once()
