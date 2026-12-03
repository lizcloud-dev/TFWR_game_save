# carrots.py —— 单无人机胡萝卜产能最大化：先同时保住 hay / wood，再尽量多种胡萝卜
#
# 为什么不能只看 wood：
#   plant(Entities.Carrot) 会同时扣 hay 和 wood，且两种数量相同、随 Carrots 升级按 2 倍增长。
#   只设 "wood > 500" 之类的门槛会出现木头越堆越多、干草见底、胡萝卜停种。这里分别监控两种耗材。
#
# 地块分区（按列，随库存动态调整）：
#   [0, n_grass)             -> 干草：Grassland 上自动复长(约 0.5s)，收割即得 hay，不花耗材
#   [n_grass, size-n_wood)   -> 胡萝卜：必须 Soil，成熟就收并立刻补种
#   [size-n_wood, size)      -> 木材：棋盘格 (x+y)%2==0 种树，其余种灌木；Soil 防止草自动占位
#   树的正北/东/南/西每有一棵树，生长时间翻倍；棋盘格里树只在对角相接，互不拖慢，
#   灌木不拖慢树还继续产 wood。胡萝卜区在中间，扩大任一种供给区都只会吃掉胡萝卜列。
#
# 关键实现：
#   - 不写死成本：初值取 2**(num_unlocked(Unlocks.Carrots)-1)，
#     第一次成功 plant(Entities.Carrot) 后用 num_items() 前后差值实测真实的 hay/wood 单价。
#   - 只有 plant() 真的成功才算种下；任一种耗材不够就留空，下一轮再补，供给区继续生产，绝不透支。
#   - 每轮按"够补种几轮胡萝卜"的归一化缺口，最多调整 1 列：谁缺就把一列胡萝卜改给谁，
#     两种都富余就把多余的供给列还给胡萝卜，自动收敛到胡萝卜列最多的布局。
#   - 草复长最快，供给不足时对草区加做额外巡逻，多收几遍 hay，把更多列留给胡萝卜。
#   - 浇水把生长速度线性提到最高 5x；肥料会让作物感染（收获时一半产量变 Weird_Substance），
#     对胡萝卜是净亏损，因此全程不施肥。
#   - prepare() / run_once() 供 AutoUnlock.py 缺 Items.Carrot 时按目标数量调用。

WATER_MIN = 0.75
WATER_RESERVE = 30      # 存水低于此值暂停浇水，等每 10s 的自动补水
BUFFER = 2              # 目标库存：够 BUFFER 轮"全部胡萝卜格补种"
MAX_SWEEPS = 6          # 每轮对供给区额外巡逻的上限
MIN_SUPPLY = 2          # 至少保留 1 列草 + 1 列木


def go_to(tx, ty):
	while get_pos_x() != tx:
		move(East)
	while get_pos_y() != ty:
		move(North)


def set_ground(want):
	# till() 在 Soil / Grassland 之间切换；先翻地再处理作物，避免草地自动长草占位
	if get_ground_type() != want:
		till()


def keep_wet():
	if get_water() < WATER_MIN and num_items(Items.Water) > WATER_RESERVE:
		use_item(Items.Water)


def grass_tile(x, y):
	go_to(x, y)
	set_ground(Grounds.Grassland)
	keep_wet()
	e = get_entity_type()
	if e == Entities.Grass:
		if can_harvest():
			harvest()          # 成熟才收；收完草会自动长回来
	elif e != None:
		harvest()              # 清掉旧布局残留


def wood_tile(x, y):
	go_to(x, y)
	set_ground(Grounds.Soil)
	keep_wet()
	if (x + y) % 2 == 0:
		want = Entities.Tree
	else:
		want = Entities.Bush
	e = get_entity_type()
	if e == want:
		if can_harvest():
			harvest()
	elif e != None:
		harvest()
	if get_entity_type() == None:
		plant(want)            # 树/灌木不花耗材


def carrot_tile(x, y):
	# 返回 (本次种植实际扣掉的 hay, wood)；没种成返回 (0, 0)
	go_to(x, y)
	set_ground(Grounds.Soil)
	keep_wet()
	e = get_entity_type()
	if e == Entities.Carrot:
		if can_harvest():
			harvest()          # 收胡萝卜；未成熟就留着继续长，不摧毁
	elif e != None:
		harvest()
	if get_entity_type() != None:
		return 0, 0
	h0 = num_items(Items.Hay)
	w0 = num_items(Items.Wood)
	if plant(Entities.Carrot) == False:
		return 0, 0           # hay 或 wood 不够 -> 留空，下一轮再试
	return h0 - num_items(Items.Hay), w0 - num_items(Items.Wood)


def supply_sweep(x0, x1, size, is_grass):
	# 额外巡逻：只走供给区，草成熟快，多走几遍就能不占胡萝卜地而多产 hay
	for y in range(size):
		for x in range(x0, x1):
			go_to(x, y)
			if is_grass:
				set_ground(Grounds.Grassland)
				keep_wet()
				if get_entity_type() == Entities.Grass and can_harvest():
					harvest()
			else:
				set_ground(Grounds.Soil)
				keep_wet()
				if (x + y) % 2 == 0:
					want = Entities.Tree
				else:
					want = Entities.Bush
				e = get_entity_type()
				if e == want:
					if can_harvest():
						harvest()
				elif e != None:
					harvest()
				if get_entity_type() == None:
					plant(want)


def prepare():
	clear()   # 清掉旧布局/迷宫并回到 (0,0)，不影响物品库存


size = get_world_size()
n_grass = size // 3
if n_grass < 1:
	n_grass = 1
n_wood = size // 6
if n_wood < 1:
	n_wood = 1
if n_grass + n_wood > size - 1:
	n_grass = (size - 1) // 2
	n_wood = size - 1 - n_grass

# 单价初值 = 2 ** (胡萝卜等级 - 1)，第一次成功种植后会被实测值替换
cost_h = 2 ** (num_unlocked(Unlocks.Carrots) - 1)
cost_w = cost_h
quick_print("carrot cost (estimate):", cost_h, "hay +", cost_w, "wood")


def run_once():
	global n_grass
	global n_wood
	global cost_h
	global cost_w
	size = get_world_size()
	# 扩地后重新夹紧分区，始终至少留 1 列胡萝卜、1 列草、1 列木
	if n_grass + n_wood > size - 1:
		n_grass = (size - 1) // 2
		n_wood = size - 1 - n_grass
	if n_grass < 1:
		n_grass = 1
	if n_wood < 1:
		n_wood = 1
	n_carrot = size - n_grass - n_wood

	# 归一化缺口：以"还差多少株胡萝卜的种子"为单位，方便直接比较 hay 和 wood
	hay = num_items(Items.Hay)
	wood = num_items(Items.Wood)
	need_h = cost_h * n_carrot * size * BUFFER
	need_w = cost_w * n_carrot * size * BUFFER
	gap_h = (need_h - hay) / cost_h
	gap_w = (need_w - wood) / cost_w

	if gap_h > 0 or gap_w > 0:
		if gap_h >= gap_w:                  # 干草是瓶颈
			if n_carrot > 1:
				n_grass = n_grass + 1
			elif n_wood > 1:                # 没胡萝卜列可让，就向富余的木材列借
				n_wood = n_wood - 1
				n_grass = n_grass + 1
		else:                              # 木材是瓶颈
			if n_carrot > 1:
				n_wood = n_wood + 1
			elif n_grass > 1:
				n_grass = n_grass - 1
				n_wood = n_wood + 1
	elif hay > need_h * 2 and wood > need_w * 2 and n_grass + n_wood > MIN_SUPPLY:
		# 两种耗材都有 2 倍以上余量：把富余更多的那一列还给胡萝卜
		surplus_h = hay / need_h
		surplus_w = wood / need_w
		if surplus_h >= surplus_w:
			if n_grass > 1:
				n_grass = n_grass - 1
			elif n_wood > 1:
				n_wood = n_wood - 1
		else:
			if n_wood > 1:
				n_wood = n_wood - 1
			elif n_grass > 1:
				n_grass = n_grass - 1

	# 用调整后的布局重算目标，供本轮额外巡逻使用
	n_carrot = size - n_grass - n_wood
	need_h = cost_h * n_carrot * size * BUFFER
	need_w = cost_w * n_carrot * size * BUFFER

	# 单遍扫描所有格子；三种作物同时生长
	for y in range(size):
		for x in range(size):
			if x < n_grass:
				grass_tile(x, y)
			elif x >= size - n_wood:
				wood_tile(x, y)
			else:
				dh, dw = carrot_tile(x, y)
				if dh > 0 and dw > 0 and (dh != cost_h or dw != cost_w):
					cost_h = dh
					cost_w = dw
					quick_print("carrot cost (measured):", cost_h, "hay /", cost_w, "wood")

	# 供给仍不足时加做额外巡逻；草 0.5s 复长，多收几遍最划算
	sweeps = 0
	while num_items(Items.Hay) < need_h and sweeps < MAX_SWEEPS:
		supply_sweep(0, n_grass, size, True)
		sweeps = sweeps + 1
	sweeps = 0
	while num_items(Items.Wood) < need_w and sweeps < MAX_SWEEPS:
		supply_sweep(size - n_wood, size, size, False)
		sweeps = sweeps + 1


if __name__ == "__main__":
	prepare()
	while True:
		run_once()
