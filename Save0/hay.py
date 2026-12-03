# 独立运行的收割脚本：在游戏里选择 hay.py 执行；也可被 AutoUnlock.py 导入调用。
# 按蛇形路线走遍每一个格子（偶数行向东，奇数行向西，行末向北换行）。
# 每格先用 can_harvest() 判断：成熟就收获，未成熟则跳过，然后前往下一个格子；
# 不对未成熟作物调用 harvest()，避免直接把它摧毁，留到下一轮再收。
# 世界边界会自动环绕，因此从任意起点出发也能覆盖全部格子；
# W = get_world_size() 每轮重新读取，扩地后新增的格子会自动纳入扫描。
# prepare() / run_once()：供 AutoUnlock.py 按目标库存调用，一次只跑一轮，
# 顶层无限循环放在 __main__ 里，避免 import 时主控脚本永远拿不回控制权。
#
# ---------------------------------------------------------------------------
# 巨型农场（Unlocks.Megafarm）：按行把农场切成 min(max_drones(), W) 段，
# 每段一台无人机并行收割，吞吐约随无人机数量线性提升。
#   - 子机内存互不共享，所有每轮会变的参数都通过 spawn_drone(task, *args) 显式传入；
#     子机 return 的值由 wait_for() 取回并累加（本脚本统一返回 0）。
#   - run_once() 在返回前 wait_for() 全部子机，保证 AutoUnlock.py 换产线时
#     prepare() -> clear() 不会误杀仍在工作的子机（clear() 会销毁所有无人机）。
#   - 子机只在自己的行段内作业，格子互不重叠，不会有两机同格抢收 / 重复翻地；
#     get_water() 是逐格的，也不会互相冲掉水位。
#   - 子机只需 go_to() 一次到段首，段内蛇形每格 1 步，比逐格 go_to 省大量 tick。
#   - 未解锁 Megafarm 时 fleet_size() 返回 1，自动退回原来的单无人机路径。
# 这组 fleet_size()/parallel()/walk_band() 在四个产线脚本里各存一份，
# 故意不抽成公共模块：避免 import 顺序 / 循环导入影响 AutoUnlock.py。
# ---------------------------------------------------------------------------
# 耗材自动补给：本脚本只收割自动复长的草，从不 plant()，也没有浇水 / 施肥，
# 因此没有任何"对应的产线"能把耗材刷到 10k，SUPPLIERS 为空即不切换产线。
# 保留与其它产线一致的 ensure_supplies() 入口，便于以后扩展。
# ---------------------------------------------------------------------------

RESTOCK_TO = 10000
RESTOCK_ROUNDS = 400
SUPPLIERS = []
INPUT_ENTITIES = []          # 不调用 plant()，所以没有种植耗材需要检查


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
			fallback.append([y0, y1])   # 已达上限：这一轮父机自己补跑
		else:
			handles.append(d)
		b = b + 1
	# 父机不空等，先跑第 0 段；子机的返回值最后统一累加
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


def work_tile(x, y):
	if can_harvest():
		harvest()
	# 从别的产线切过来时地面可能还是 Soil，翻回 Grassland 草才会自动复长
	if get_ground_type() != Grounds.Grassland:
		till()


def hay_band(y0, y1, W, p):
	walk_band(0, W, y0, y1)
	return 0


def restock(item, name, mod):
	# 切到耗材产线刷到 10k，再切回最初的脚本：prepare() -> clear() 重建布局、销毁子机
	if num_items(item) >= RESTOCK_TO:
		return
	quick_print("hay.py: low on", item, "->", name, "until", RESTOCK_TO)
	mod.prepare()
	r = 0
	while num_items(item) < RESTOCK_TO and r < RESTOCK_ROUNDS:
		mod.run_once()
		r = r + 1
	quick_print("hay.py: back from", name, item, num_items(item))
	prepare()


def ensure_supplies():
	# 每轮开头调用；用 get_cost() 动态读种植成本，当前无 plant() 所以是零成本检查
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


def run_once():
	ensure_supplies()
	W = get_world_size()
	parallel(hay_band, W, [0])


if __name__ == "__main__":
	prepare()
	while True:
		run_once()
