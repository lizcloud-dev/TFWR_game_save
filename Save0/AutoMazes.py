# 全图迷宫自动化：生成 -> 识别 -> 寻路 -> 收获宝藏 -> 循环
# 迷宫从脚下的灌木向东北方向生长且不会环绕边界，所以必须先 clear() 回到 (0,0) 再种灌木，
# 否则迷宫会被世界边界截断，铺不满整张图。
# 当前存档未解锁字典/集合与 abs()，所以用一维列表 visited[y * W + x] 记录已访问的格子，
# 用"走一步后到宝藏的平方距离"给四个方向排序，实现带回溯的启发式深度优先寻路。
# 迷宫是无环的树，距离启发式下单机 DFS 已接近最优；并行重复跑多遍 DFS 只会把
# 总动作数（以及 Power 消耗）按机数放大，却几乎不缩短墙钟时间，所以这里保持单机。
# prepare() / run_once() 供 AutoUnlock.py 在缺 Items.Gold 时按目标数量调用；
# 顶层无限循环放在 __main__ 里，避免 import 时阻塞主控脚本。

DIRS = [North, East, South, West]   # 0=北 1=东 2=南 3=西
BACK = [South, West, North, East]   # 反方向，用于回溯
DX = [0, 1, 0, 0 - 1]
DY = [1, 0, 0 - 1, 0]

waiting = [False]          # 用列表存"缺物质"提示状态，避免依赖 global


def in_maze():
	t = get_entity_type()
	return t == Entities.Hedge or t == Entities.Treasure


def dir_order(x, y, tx, ty):
	# 越靠近宝藏的方向越优先；不用 abs()，改用平方距离
	order = [0, 1, 2, 3]
	score = [0, 0, 0, 0]
	for i in range(4):
		ex = tx - (x + DX[i])
		ey = ty - (y + DY[i])
		score[i] = ex * ex + ey * ey
	# 选择排序：只有 4 个元素，不需要字典或集合
	for i in range(4):
		for j in range(i + 1, 4):
			if score[j] < score[i]:
				t = score[i]
				score[i] = score[j]
				score[j] = t
				t = order[i]
				order[i] = order[j]
				order[j] = t
	return order


def solve_maze(size):
	# 自动识别：measure() 在迷宫任意格子都返回宝藏坐标 (x, y)
	target = measure()
	if target == None:
		return False
	tx, ty = target

	visited = []
	for i in range(size * size):
		visited.append(0)
	visited[get_pos_y() * size + get_pos_x()] = 1
	path = []      # 从起点走到当前格子的方向索引，回溯时按反方向退回
	found = False
	running = True
	while running:
		if get_entity_type() == Entities.Treasure:
			# 只有踩在宝藏上才能收；收其它格子会让迷宫直接消失且拿不到金币
			harvest()
			found = True
			running = False
		else:
			x = get_pos_x()
			y = get_pos_y()
			order = dir_order(x, y, tx, ty)
			stepped = False
			i = 0
			while i < 4 and stepped == False:
				k = order[i]
				nx = x + DX[k]
				ny = y + DY[k]
				# 越过世界边界会环绕到另一侧，必须排除，否则会走出迷宫
				if nx >= 0 and nx < size and ny >= 0 and ny < size:
					idx = ny * size + nx
					if visited[idx] == 0 and can_move(DIRS[k]):
						if move(DIRS[k]):
							visited[idx] = 1
							path.append(k)
							stepped = True
				i = i + 1
			if stepped == False:
				if len(path) == 0:
					running = False
				else:
					k = pop(path)
					if move(BACK[k]) == False:
						running = False
	return found


def spawn_maze(size, substance):
	clear()        # 清掉旧迷宫/作物，并把无人机放回 (0,0)
	if get_ground_type() != Grounds.Soil:
		till()
	if get_entity_type() != None:
		harvest()
	if plant(Entities.Bush) == False:
		return False
	use_item(Items.Weird_Substance, substance)
	# 生成成功时脚下已是迷宫，measure() 返回宝藏坐标；失败时脚下还是灌木，返回 None
	return measure() != None


def prepare():
	# 启动时若脚下已是迷宫（上次脚本中断留下的），先解掉再刷新
	if in_maze():
		solve_maze(get_world_size())
	waiting[0] = False


def run_once():
	# 返回 True 表示本轮解掉了一个宝藏（金币增加）；缺 Weird_Substance 时返回 False，
	# 由 AutoUnlock.py 捕获后调用 woods.py 补足。
	size = get_world_size()
	substance = size * 2 ** (num_unlocked(Unlocks.Mazes) - 1)
	if num_items(Items.Weird_Substance) < substance:
		if waiting[0] == False:
			quick_print("Not enough Items.Weird_Substance, waiting for refill")
			waiting[0] = True
		return False
	waiting[0] = False
	if spawn_maze(size, substance):
		return solve_maze(size)
	return False


if __name__ == "__main__":
	prepare()
	while True:
		run_once()
