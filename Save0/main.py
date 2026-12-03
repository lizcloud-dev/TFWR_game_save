# 布局（6x6）：x=0 草；x=1、2 木材区；x=3、4、5 胡萝卜。
# 木材区按 (x + y) % 2 棋盘格种树，另一半种灌木：树的正北/东/西/南每有一棵树，
# 生长时间就翻倍（最多 16 倍），棋盘格里树只在对角相接，互不拖慢；灌木不拖慢树还继续产木头。
# 肥料只给树用：树 7 秒最慢、每棵 5 木头，而木头又是胡萝卜的种子成本。
# 肥料会让作物感染（收获时一半产量变成 Weird_Substance）并把地面水清零，
# 所以先浇水再施肥、施肥后补水，限量并保留库存；草、灌木、胡萝卜都不施肥。
# 灌木/树/胡萝卜一律种在土壤上：草在草地会自动长回来，把补种的位置占掉。

FERT_RESERVE = 10
FERT_PER_ROUND = 3

def go_to(tx, ty):
	while get_pos_x() != tx:
		move(East)
	while get_pos_y() != ty:
		move(North)

def clear_except(keep):
	e = get_entity_type()
	if e != None and e != keep:
		harvest()
	if can_harvest():
		harvest()

def plant_empty(entity):
	if get_entity_type() == None:
		plant(entity)

def ensure(entity):
	e = get_entity_type()
	if e == entity:
		if can_harvest():
			harvest()
			plant(entity)
	else:
		if e != None:
			harvest()
		plant(entity)

def run_once():
	W = get_world_size()
	fert_left = FERT_PER_ROUND

	# 1) 第一列：草。草地才会自动长，别的地面翻回草地。
	for y in range(W):
		go_to(0, y)
		if get_ground_type() != Grounds.Grassland:
			till()
		clear_except(Entities.Grass)

	# 2) 第 2-3 列：棋盘格树/灌木，最大化木材收益
	for x in range(W):
		if x == 1 or x == 2:
			for y in range(W):
				go_to(x, y)
				if get_ground_type() != Grounds.Soil:
					till()
				if (x + y) % 2 == 0:
					want = Entities.Tree
				else:
					want = Entities.Bush
				ensure(want)
				if want == Entities.Tree and get_entity_type() != None and can_harvest() == False and fert_left > 0 and num_items(Items.Fertilizer) > FERT_RESERVE:
					if get_water() < 0.75:
						use_item(Items.Water)
					if use_item(Items.Fertilizer):
						fert_left = fert_left - 1
						if get_water() < 0.75:
							use_item(Items.Water)

	# 3) 第 4-6 列：胡萝卜。木头超过 500 才开始种；必须土壤，缺水就浇水。
	if num_items(Items.Wood) > 500:
		for x in range(W):
			if x > 2:
				for y in range(W):
					go_to(x, y)
					if get_ground_type() != Grounds.Soil:
						till()
					clear_except(Entities.Carrot)
					if get_water() < 0.75:
						use_item(Items.Water)
					plant_empty(Entities.Carrot)

while True:
	run_once()
