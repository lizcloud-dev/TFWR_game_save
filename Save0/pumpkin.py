# pumpkin.py —— 6x6 单无人机南瓜产量最大化
#
# 机制（游戏内 docs/unlocks/pumpkins.md）：
#   - 南瓜种在 Soil 上；方形区域内所有南瓜都完全成熟时，会自动合并成 1 个巨型南瓜。
#   - 1x1~5x5 产量是 n^3，n>=6 时是 6*n^2：6x6 = 216（再乘南瓜升级倍率），
#     正好是"满倍率"的最小尺寸。当前地块只有 6x6，所以最优解就是让整块地
#     合并成唯一一个 6x6 巨型南瓜；逐格收获只有 36，提前收获更是只有个位数。
#   - 每株南瓜成熟时有 20% 概率变成 Dead_Pumpkin，它既不能收获，也会阻止合并；
#     在枯萎南瓜上直接 plant() 会自动把它移除，不必先 harvest()。
#
# 策略：整块地只种南瓜，全程绝不提前收获。每轮蛇形扫描一遍全田：
#   空格 / 枯萎格 -> 翻土、浇水、补种；
#   其它残留     -> harvest() 清掉再种；
#   活南瓜       -> 不管成熟与否一律留着（重种会重置生长，收获会拆散巨型南瓜）。
# 当 36 格全部是"成熟且存活"的南瓜时合并已完成，此时才 harvest() 一次收走整块。
# 收获后田会清空，下一轮扫描自动重新播种，如此循环。
#
# 加速：水位 0.75 约等于 4 倍生长速度，只在播种/补种时浇到该水位；
# 成熟南瓜不再动它，避免每轮扫描都为 36 格多花一次 200 ticks 的浇水动作。
# 绝不施肥：施肥会让作物感染，收获时一半产量变成 Weird_Substance，是净亏损。
#
# 耗材（种植消耗胡萝卜）由 AutoUnlock.py 在调用前补足；plant() 失败就留空，
# 下一轮继续重试，只提示一次。
# prepare() / run_once() 供 AutoUnlock.py 按目标库存调用，一次只扫一轮。

WATER_MIN = 0.75
READY_LIMIT = 2          # measure() 不可用时，连续 2 轮"全格成熟"才收

MERGE_UNKNOWN = 0        # measure() 不返回南瓜 ID，退回全格成熟判据
MERGE_OK = 1             # 已确认整块田属于同一个巨型南瓜
MERGE_SPLIT = 2          # ID 有效但还没连成整块

log = [0]                # log[0]: 耗材不足提示是否已打印
ready = [0]              # ready[0]: 连续"全格成熟"轮数，跨 run_once() 保存


def go_to(tx, ty):
	# 越过边界会环绕，一直向东/北总能到达目标，最多 2*(W-1) 步
	while get_pos_x() != tx:
		move(East)
	while get_pos_y() != ty:
		move(North)


def keep_wet():
	# 1 桶水 +0.25；最多 4 桶，避免水耗尽或 use_item 失败时空转
	i = 0
	while get_water() < WATER_MIN and i < 4 and num_items(Items.Water) > 0:
		if use_item(Items.Water) == False:
			i = 4
		i = i + 1


def visit_tile():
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
		if log[0] == 0:
			quick_print("pumpkin: plant failed (need carrots), retrying")
			log[0] = 1
	return False


def step_along_row(W, y, i):
	# 蛇形：偶数行向东、奇数行向西，每格只走 1 步
	if i < W - 1:
		if y % 2 == 0:
			move(East)
		else:
			move(West)


def sweep(W):
	# 从 (0,0) 出发：偶数行向东、奇数行向西，行末向北换行；每格只走 1 步
	# 返回"成熟且存活"的南瓜格数；无人机位置由蛇形步数隐含，无需逐格 go_to
	good = 0
	for y in range(W):
		for i in range(W):
			if visit_tile():
				good = good + 1
			step_along_row(W, y, i)
		move(North)
	return good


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


def prepare():
	clear()                  # 清掉旧布局/作物并回到 (0,0)，水位会保留
	ready[0] = 0
	log[0] = 0


def run_once():
	# 一次只扫一遍全田；达到合并条件才 harvest()，否则留到下一轮继续长
	W = get_world_size()
	go_to(0, 0)
	good = sweep(W)
	if good == W * W:
		ready[0] = ready[0] + 1
		status = merge_status(W)
		# ID 确认合并就立刻收；否则连续 READY_LIMIT 轮全格成熟也收，
		# 避免 measure() 行为异常时永远等下去
		if status == MERGE_OK or ready[0] >= READY_LIMIT:
			before = num_items(Items.Pumpkin)
			go_to(0, 0)
			harvest()                # 一次收走整个 6x6 巨型南瓜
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
