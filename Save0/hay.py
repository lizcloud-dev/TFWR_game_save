# 独立运行的收割脚本：在游戏里选择 hay.py 执行。
# 按蛇形路线走遍每一个格子（偶数行向东，奇数行向西，行末向北换行）。
# 每格先用 can_harvest() 判断：成熟就收获，未成熟则跳过，然后前往下一个格子；
# 不对未成熟作物调用 harvest()，避免直接把它摧毁，留到下一轮再收。
# 世界边界会自动环绕，因此从任意起点出发也能覆盖全部格子；
# W = get_world_size() 每轮重新读取，扩地后新增的格子会自动纳入扫描。

def walk_row(direction, size):
	for x in range(size):
		if can_harvest():
			harvest()
		if x < size - 1:
			move(direction)

while True:
	W = get_world_size()
	for y in range(W):
		if y % 2 == 0:
			walk_row(East, W)
		else:
			walk_row(West, W)
		move(North)
