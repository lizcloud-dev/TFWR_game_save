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


def go_to(tx, ty):
	while get_pos_x() != tx:
		move(East)
	while get_pos_y() != ty:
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


def visit(x, y, want):
	go_to(x, y)
	# 统一翻成土壤，防止草地自动长草占掉补种的位置
	if get_ground_type() != Grounds.Soil:
		till()
	keep_wet()
	ensure(want)               # 自然长熟的株：全额木头，不施肥
	if get_entity_type() != want:
		return                 # plant() 失败（耗材不足），留空等下一轮，别浪费肥料
	if FERTILIZE == False or can_harvest():
		return
	if (x + y + round_no[0]) % FERT_SHARE != 0:
		return                 # 本轮不轮到这格，让它自然长
	if want == Entities.Bush and num_items(Items.Fertilizer) <= FERT_BUSH_MIN:
		return                 # 肥料紧张时优先留给产量更高的树
	if force_grow(want) == False:
		return
	if can_harvest():
		harvest()              # 感染株：一半木头转成 Items.Weird_Substance
		plant(want)            # 立刻补种，下一轮自然长熟，继续拿全额木头
		keep_wet()


def run_once():
	W = get_world_size()
	for y in range(W):
		for x in range(W):
			if (x + y) % 2 == 0:
				visit(x, y, Entities.Tree)
			elif FILL_WITH_BUSHES:
				visit(x, y, Entities.Bush)
			else:
				go_to(x, y)
				keep_empty()
	round_no[0] = round_no[0] + 1


def prepare():
	clear()


if __name__ == "__main__":
	prepare()
	while True:
		run_once()
