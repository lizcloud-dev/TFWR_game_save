# 独立运行的木材脚本：在游戏里选择 woods.py 执行；也可被 AutoUnlock.py 导入调用。
# 整块地都用于产木头：树按棋盘格种在 (x + y) % 2 == 0 的格子上。
# 这样任意两棵树只在对角相接，正北/东/西/南都不会有别的树，
# 生长时间不会被翻倍；所有格子都种树反而会让中间的树慢 2^4 = 16 倍，木头更少。
# W = get_world_size() 每轮重新读取，扩地后新增的格子会自动按同一规则补种，无需改代码。
#
# 施肥：use_item(Items.Fertilizer) 让脚下植株少 2 秒生长时间，并把它标记为感染；
# 感染株收获时一半产量变成 Items.Weird_Substance，另一半仍然是木头。
# 因此每格走两步：先收自然长熟的株（全额木头），再补种一株用肥料催熟、当场收走
# （不必多等一轮 = 木头更快到手，同时稳定产出 Weird_Substance）。
# 树 7 秒 / 灌木 4 秒，单株最多 4 / 2 份肥料；水位 0.75 约 4 倍速，通常 1 份就够。
# 旧版本施肥会把该格水抽干，所以每次施肥前都先确认水位；新版本不抽干时这只花 1 tick。
# 肥料每 10 秒自动补 1 份（升级翻倍），用 FERT_RESERVE + FERT_SHARE 限速：
# 每轮只催熟 1/FERT_SHARE 的格子并逐轮轮换，库存见底就自动退回自然生长，木头照常产。
# 感染不会自行扩散；只有 use_item(Items.Weird_Substance) 会翻转感染态，
# 而它用在灌木上是"生成迷宫"，会毁掉整片农场，所以本脚本只产出、绝不消耗它。
# AutoUnlock.py 缺 Items.Wood / Items.Weird_Substance 时都会调用本脚本的 run_once()。
#
# ---------------------------------------------------------------------------
# 巨型农场（Unlocks.Megafarm）：按行切成 min(max_drones(), W) 段并行作业。
#   - 子机内存互不共享：施肥轮换用的 round_no 由父机算好后通过参数列表传进去，
#     所有子机看到同一个轮次，不会各自错开；返回值由 wait_for() 取回。
#   - run_once() 返回前 wait_for() 全部子机，保证换产线时 prepare() -> clear() 安全。
#   - 每台机只碰自己行段的格子；水位逐格读取、肥料库存是全局的，
#     FERT_RESERVE / FERT_SHARE 的限速在并行下依旧按全场 1/FERT_SHARE 生效。
#   - 段内蛇形走位；父机先走到段首再 spawn_drone()，子机就出生在自己的行段，几乎零赶路。
#   - 未解锁 Megafarm 时自动退回原来的单无人机路径。
# ---------------------------------------------------------------------------
# 耗材自动补给：树 / 灌木的 get_cost() 无种植耗材；真正消耗的水与肥料由游戏
# 每 10s 自动补给（docs/unlocks/watering.md、fertilizer.md），没有产线能刷到
# 10k，所以 SUPPLIERS 为空、本脚本不会切换产线。脚本内的 WATER_RESERVE /
# FERT_RESERVE 已经做了限速，库存见底就跳过浇水 / 施肥，木头照常产。
# ---------------------------------------------------------------------------

RESTOCK_TO = 10000
RESTOCK_ROUNDS = 400
SUPPLIERS = []
INPUT_ENTITIES = [Entities.Tree, Entities.Bush]

FILL_WITH_BUSHES = True
# True : 另一半格子种灌木（不是树，不会拖慢树），继续产木头，总产量更高
# False: 另一半格子留空，农场里只有树；空地会翻成土壤，防止草自动长出来占位

FERTILIZE = True
FERT_RESERVE = 20          # 肥料低于此值暂停施肥，等自动补给
FERT_SHARE = 3             # 每轮只催熟约 1/3 的格子，逐轮轮换，避免一轮打空库存
FERT_BUSH_MIN = 100        # 库存低于此值只催熟树：树产量高，一份肥料换更多木头/物质
FERT_DOSES_TREE = 4        # 7 秒 / 2 秒
FERT_DOSES_BUSH = 2        # 4 秒 / 2 秒

WATER_MIN = 0.75           # 水位 0.75 约 4 倍生长速度
WATER_RESERVE = 30
MAX_WATER_DOSES = 4        # 1 桶水 +0.25，最多补到 1.0

round_no = [0]             # 用列表存轮次，避免依赖 global
job = [[0]]                # 当前行段的只读参数 [round_no]，每台无人机各有一份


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
	i = 0
	while get_water() < WATER_MIN and i < MAX_WATER_DOSES and num_items(Items.Water) > WATER_RESERVE:
		if use_item(Items.Water) == False:
			i = MAX_WATER_DOSES
		i = i + 1


def ensure(entity):
	# 目标植物：熟了就收并立刻补种，没熟就留着继续长；
	# 其它植物（草、胡萝卜、旧布局残留）一律清掉腾位置。
	e = get_entity_type()
	if e == entity:
		if can_harvest():
			harvest()
			plant(entity)
	else:
		if e != None:
			harvest()
		plant(entity)


def keep_empty():
	# 空地留在草地上会自动长草，所以统一翻成土壤。
	e = get_entity_type()
	if e != None:
		harvest()
	if get_ground_type() != Grounds.Soil:
		till()


def force_grow(entity):
	# 把脚下未成熟的植株催熟、感染；返回是否真的施上了肥料。
	max_doses = FERT_DOSES_TREE
	if entity == Entities.Bush:
		max_doses = FERT_DOSES_BUSH
	used = 0
	fertilized = False
	running = True
	while running and used < max_doses and can_harvest() == False:
		if num_items(Items.Fertilizer) <= FERT_RESERVE:
			running = False
		else:
			keep_wet()
			if use_item(Items.Fertilizer) == False:
				# 已成熟 / 不能用：不扣物品，也不要空转
				running = False
			else:
				fertilized = True
				used = used + 1
	return fertilized


def visit(x, y, want, r):
	# 无人机已在该格；地面统一翻成 Soil，防止草地自动长草占掉补种的位置
	if get_ground_type() != Grounds.Soil:
		till()
	keep_wet()
	ensure(want)               # 自然长熟的株：全额木头，不施肥
	if get_entity_type() != want:
		return                 # plant() 失败（耗材不足），留空等下一轮，别浪费肥料
	if FERTILIZE == False or can_harvest():
		return
	if (x + y + r) % FERT_SHARE != 0:
		return                 # 本轮不轮到这格，让它自然长
	if want == Entities.Bush and num_items(Items.Fertilizer) <= FERT_BUSH_MIN:
		return                 # 肥料紧张时优先留给产量更高的树
	if force_grow(want) == False:
		return
	if can_harvest():
		harvest()              # 感染株：一半木头转成 Items.Weird_Substance
		plant(want)            # 立刻补种，下一轮自然长熟，继续拿全额木头
		keep_wet()


def work_tile(x, y):
	if (x + y) % 2 == 0:
		visit(x, y, Entities.Tree, job[0][0])
	elif FILL_WITH_BUSHES:
		visit(x, y, Entities.Bush, job[0][0])
	else:
		keep_empty()


def wood_band(y0, y1, W, p):
	job[0] = p                 # p = [本轮轮次]，每台机只写自己的那份
	walk_band(0, W, y0, y1)
	return 0


def restock(item, name, mod):
	# 切到耗材产线刷到 10k，再切回最初的脚本：prepare() -> clear() 重建布局、销毁子机
	if num_items(item) >= RESTOCK_TO:
		return
	quick_print("woods.py: low on", item, "->", name, "until", RESTOCK_TO)
	mod.prepare()
	r = 0
	while num_items(item) < RESTOCK_TO and r < RESTOCK_ROUNDS:
		mod.run_once()
		r = r + 1
	quick_print("woods.py: back from", name, item, num_items(item))
	prepare()


def ensure_supplies():
	# 每轮开头调用；用 get_cost() 动态读种植成本，SUPPLIERS 为空时不切换产线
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


def run_once():
	ensure_supplies()
	W = get_world_size()
	parallel(wood_band, W, [round_no[0]])
	round_no[0] = round_no[0] + 1


def prepare():
	clear()


if __name__ == "__main__":
	prepare()
	while True:
		run_once()
