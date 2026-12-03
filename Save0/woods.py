# 独立运行的木材脚本：在游戏里选择 woods.py 执行。
# 整块地都用于产木头：树按棋盘格种在 (x + y) % 2 == 0 的格子上。
# 这样任意两棵树只在对角相接，正北/东/西/南都不会有别的树，
# 生长时间不会被翻倍；所有格子都种树反而会让中间的树慢 2^4 = 16 倍，木头更少。
# W = get_world_size() 每轮重新读取，扩地后新增的格子会自动按同一规则补种，无需改代码。

FILL_WITH_BUSHES = True
# True : 另一半格子种灌木（不是树，不会拖慢树），继续产木头，总产量更高
# False: 另一半格子留空，农场里只有树；空地会翻成土壤，防止草自动长出来占位


def go_to(tx, ty):
	while get_pos_x() != tx:
		move(East)
	while get_pos_y() != ty:
		move(North)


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


def run_once():
	W = get_world_size()
	for y in range(W):
		for x in range(W):
			go_to(x, y)
			if (x + y) % 2 == 0:
				ensure(Entities.Tree)
			else:
				if FILL_WITH_BUSHES:
					ensure(Entities.Bush)
				else:
					keep_empty()


while True:
	run_once()
