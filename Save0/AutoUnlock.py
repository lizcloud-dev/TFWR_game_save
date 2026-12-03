# AutoUnlock.py —— 科技树自动升级调度器（在游戏里选择本文件执行）
#
# 自动识别：get_cost(Unlocks.X) 返回下一级升级的价格字典，满级时返回 {}；
#           num_unlocked(Unlocks.X) 给出当前等级，unlock(Unlocks.X) 用于购买。
#
# 本次修复（"木头已够却还在刷 woods"）：
#   1) 旧版 run_with() 把 choose_target() 那一刻的价格冻结成 target，必须刷到才返回；
#      而 buy_affordable() 只在 main() 循环开头跑一次。于是刷资源途中其它升级
#      （如 Watering 第 6 级 205000 木头）已经买得起，脚本却仍在为 Grass 的
#      312000 木头死刷。现在每 CHECK_EVERY 轮调用 recheck()：先 buy_affordable()
#      再重读 get_cost()，目标一旦被买掉 / 涨价 / 已达标就立刻停刷并重新选目标。
#   2) 购买统一收敛到 buy_affordable()。main() 不再拿过期的 cost 去 unlock(u)，
#      避免用旧价格购买失败后把该节点永久塞进 blocked。
#   3) choose_target() 改为选"加权缺口最小"的可生产升级，不再永远盯着列表第一个
#      Unlocks.Grass（它每级木头价格按 5 倍涨，会无限刷木头、饿死其它升级）。
#
# 为什么用 import 而不是"切换运行中的脚本"：
#   这个存档已解锁 Unlocks.Import，但没有 Megafarm（spawn_drone 不可用），
#   游戏也没有 exec() / 运行时切换脚本的接口；import 一个文件会把它整个执行一遍且只执行一次。
#   5 个产资源脚本原本顶层都是 while True，直接 import 会让主控永远拿不回控制权。
#   因此它们都改成 prepare() + run_once()，顶层无限循环放在 __main__ 里：
#   独立运行行为不变，被 AutoUnlock.py 导入时只暴露"跑一轮"的接口，可按目标库存调用。
#
# 资源 -> 脚本（按题目要求）：
#   Items.Hay              -> hay.py
#   Items.Wood             -> woods.py
#   Items.Carrot           -> carrots.py
#   Items.Pumpkin          -> pumpkin.py        （种南瓜要胡萝卜，调用前先用 carrots.py 补足种子）
#   Items.Gold             -> AutoMazes.py
#   Items.Weird_Substance  -> woods.py          （woods.py 施肥催熟，感染株收获时产出奇怪物质）
#   缺金币时若 AutoMazes.py 提示缺 Items.Weird_Substance，先调用 woods.py 刷够
#   一次迷宫所需的量，再回到 AutoMazes.py。
#   调度器严格串行：任何时刻只有一个 run_once() 在跑，换产线会 prepare() -> clear()。
#
# 关于 output.txt：它是游戏输出日志，脚本内没有读文件的接口，
# 所以这里直接用 num_items(Items.Weird_Substance) 判断是否缺奇怪物质，
# 并用 quick_print 把同样的提示写进输出（即 output.txt）。

import hay
import woods
import carrots
import pumpkin
import AutoMazes

# 科技树扫描顺序：仅作为缺口相同/购买时的优先次序；未在表里的是需要
# Bone / Cactus / Power 等本存档没有产线的项目，get_cost 仍会报告其未完成状态。
UNLOCK_ORDER = [
	Unlocks.Grass, Unlocks.Trees, Unlocks.Watering, Unlocks.Fertilizer,
	Unlocks.Carrots, Unlocks.Pumpkins, Unlocks.Speed, Unlocks.Expand,
	Unlocks.Sunflowers, Unlocks.Cactus, Unlocks.Mazes, Unlocks.Timing,
	Unlocks.Utilities, Unlocks.Costs, Unlocks.Dictionaries, Unlocks.Lists,
	Unlocks.Functions, Unlocks.Variables, Unlocks.Operators, Unlocks.Loops,
	Unlocks.Senses, Unlocks.Import, Unlocks.Plant, Unlocks.Auto_Unlock,
	Unlocks.Debug, Unlocks.Debug_2, Unlocks.Hats, Unlocks.Megafarm,
	Unlocks.Simulation, Unlocks.Polyculture, Unlocks.Dinosaurs,
	Unlocks.Leaderboard, Unlocks.The_Farmers_Remains, Unlocks.Top_Hat,
]

PRODUCERS = {
	Items.Hay: ["hay.py", hay],
	Items.Wood: ["woods.py", woods],
	Items.Carrot: ["carrots.py", carrots],
	Items.Pumpkin: ["pumpkin.py", pumpkin],
	Items.Gold: ["AutoMazes.py", AutoMazes],
	Items.Weird_Substance: ["woods.py", woods],
}

# 同一升级缺多种资源时按此顺序补齐，减少来回换布局
FARM_ORDER = [
	Items.Hay, Items.Wood, Items.Carrot,
	Items.Pumpkin, Items.Weird_Substance, Items.Gold,
]

# 连续多少轮库存没有增长就算卡住（南瓜合并要等生长，给得宽一些）
STALL_LIMITS = {
	Items.Hay: 10,
	Items.Wood: 15,
	Items.Carrot: 25,
	Items.Pumpkin: 120,
	Items.Weird_Substance: 30,
	Items.Gold: 8,
}

# 选目标时按"还差多少"加权：金币要靠迷宫，单位产出比木头/南瓜慢得多
ITEM_WEIGHT = {
	Items.Hay: 1,
	Items.Wood: 1,
	Items.Carrot: 1,
	Items.Pumpkin: 1,
	Items.Weird_Substance: 1,
	Items.Gold: 10,
}

MAX_ROUNDS = 600            # 单种资源最多跑多少轮，之后回到外层重新评估
CHECK_EVERY = 6            # 刷资源时每隔多少轮重新检查一次科技树
PUMPKIN_SEED_ROUNDS = 3     # 每次补货给 pumpkin.py 预留够铺满全场 3 轮的胡萝卜种子
PUMPKIN_CHECK_EVERY = 20    # 刷南瓜时每隔多少轮检查一次胡萝卜种子

current = [""]
blocked = []


def report_pending(verbose):
	todo = []
	for u in UNLOCK_ORDER:
		cost = get_cost(u)
		if len(cost) > 0:
			todo.append(u)
	quick_print("incomplete upgrades:", len(todo))
	if verbose == False:
		return
	for u in todo:
		cost = get_cost(u)
		farmable = True
		for item in cost:
			if num_items(item) < cost[item] and (item in PRODUCERS) == False:
				farmable = False
		quick_print("  pending", u, "level", num_unlocked(u), "farmable", farmable)
		for item in cost:
			quick_print("    need", item, cost[item], "have", num_items(item))


def buy_affordable():
	# 唯一的购买入口：main() 循环开头 + 长时间 farming 中途的 recheck() 都会调用。
	# unlock() 失败（前置科技没开）就把该节点屏蔽，避免每轮无限重试。
	bought = False
	for u in UNLOCK_ORDER:
		if u in blocked:
			continue
		cost = get_cost(u)
		if len(cost) == 0:
			continue
		affordable = True
		for item in cost:
			if num_items(item) < cost[item]:
				affordable = False
		if affordable:
			if unlock(u):
				quick_print("unlocked", u, "-> level", num_unlocked(u))
				bought = True
			else:
				quick_print("unlock() failed, prerequisites missing:", u)
				blocked.append(u)
	return bought


def upgrade_gap(cost):
	# 还差多少资源（按生产难度加权），用来挑"最近的一步"
	gap = 0
	for item in cost:
		if num_items(item) < cost[item]:
			weight = 1
			if item in ITEM_WEIGHT:
				weight = ITEM_WEIGHT[item]
			gap = gap + (cost[item] - num_items(item)) * weight
	return gap


def choose_target():
	# 选缺口最小的可生产升级；旧版固定选 UNLOCK_ORDER 第一个（Grass），
	# 会一直为指数涨价的木头刷 woods.py，其它升级永远排不到。
	best_u = None
	best_cost = None
	best_gap = 0
	for u in UNLOCK_ORDER:
		if u in blocked:
			continue
		cost = get_cost(u)
		if len(cost) == 0:
			continue
		farmable = True
		for item in cost:
			if num_items(item) < cost[item] and (item in PRODUCERS) == False:
				farmable = False
		if farmable == False:
			continue
		gap = upgrade_gap(cost)
		if best_u == None or gap < best_gap:
			best_u = u
			best_cost = cost
			best_gap = gap
	return best_u, best_cost


def maze_substance_need():
	# 与 AutoMazes.py 完全一致：铺满全场一次迷宫所需的奇怪物质
	return get_world_size() * 2 ** (num_unlocked(Unlocks.Mazes) - 1)


def switch(mod, name):
	# 换产线时调用该脚本的 prepare()（清场 / 复位状态），同一产线连续跑不重复清场
	if current[0] != name:
		mod.prepare()
		current[0] = name


def recheck(u, level, item, target):
	# 刷资源途中重新评估科技树，返回 (是否继续刷, 新目标)。
	# level 是进入本次 farming 时 u 的等级；等级变了说明该升级已被买掉，必须回去重选。
	buy_affordable()
	if u in blocked:
		return False, target
	if num_unlocked(u) != level or len(get_cost(u)) == 0:
		quick_print("target upgrade changed, stop farming -> re-evaluate")
		return False, target
	now_cost = get_cost(u)
	if (item in now_cost) == False:
		return False, target
	if num_items(item) >= now_cost[item]:
		return False, target
	return True, now_cost[item]


def run_with(mod, name, item, target, stall_limit, u, level):
	switch(mod, name)
	quick_print("call", name, "to farm", item, "target", target)
	rounds = 0
	stall = 0
	last = num_items(item)
	while num_items(item) < target and rounds < MAX_ROUNDS:
		if rounds > 0 and rounds % CHECK_EVERY == 0:
			keep_going, target = recheck(u, level, item, target)
			if keep_going == False:
				return True
			# 刚买过升级可能扣掉了这个资源：重置基准，别把扣库存误判成"卡住"
			last = num_items(item)
			stall = 0
		# 南瓜每株都要扣胡萝卜，目标较大时中途会断种；定期回 carrots.py 补一批再切回来
		if item == Items.Pumpkin and rounds % PUMPKIN_CHECK_EVERY == 0:
			seed = get_cost(Entities.Pumpkin)
			if Items.Carrot in seed:
				W = get_world_size()
				min_seed = seed[Items.Carrot] * W * W
				if num_items(Items.Carrot) < min_seed:
					quick_print("pumpkin.py low on carrot seeds -> carrots.py")
					ensure_carrots_for_pumpkins(u, level)
					switch(mod, name)
		mod.run_once()
		rounds = rounds + 1
		now = num_items(item)
		if now <= last:
			stall = stall + 1
		else:
			stall = 0
		last = now
		if stall >= stall_limit:
			quick_print(name, "stalled at", now, "/", target)
			return False
	if rounds >= MAX_ROUNDS:
		quick_print(name, "batch limit reached, re-evaluate", item, num_items(item), "/", target)
	return True


def ensure_carrots_for_pumpkins(u, level):
	# pumpkin.py 每次 plant(Entities.Pumpkin) 都扣胡萝卜；先用 carrots.py 备好种子
	seed = get_cost(Entities.Pumpkin)
	if (Items.Carrot in seed) == False:
		return
	W = get_world_size()
	need = seed[Items.Carrot] * W * W * PUMPKIN_SEED_ROUNDS
	if num_items(Items.Carrot) < need:
		quick_print("pumpkin.py needs carrot seeds -> carrots.py")
		run_with(carrots, "carrots.py", Items.Carrot, need, STALL_LIMITS[Items.Carrot], u, level)


def ensure_substance(u, level):
	# output.txt 里的 "Not enough Items.Weird_Substance"：游戏内不能读文件，
	# 直接按库存判断；不足就调用 woods.py 刷到"够跑一次 AutoMazes.py"为止。
	need = maze_substance_need()
	if num_items(Items.Weird_Substance) >= need:
		return True
	quick_print("AutoMazes.py: missing Items.Weird_Substance, need", need, "-> woods.py")
	return run_with(woods, "woods.py", Items.Weird_Substance, need, STALL_LIMITS[Items.Weird_Substance], u, level)


def farm_gold(target, u, level):
	if num_unlocked(Unlocks.Mazes) == 0:
		quick_print("Unlocks.Mazes not unlocked yet, cannot farm gold")
		return False
	rounds = 0
	stall = 0
	last = num_items(Items.Gold)
	while num_items(Items.Gold) < target and rounds < MAX_ROUNDS:
		if rounds > 0 and rounds % CHECK_EVERY == 0:
			keep_going, target = recheck(u, level, Items.Gold, target)
			if keep_going == False:
				return True
			last = num_items(Items.Gold)
			stall = 0
		if ensure_substance(u, level) == False:
			quick_print("woods.py cannot supply enough Items.Weird_Substance for AutoMazes.py")
			return False
		switch(AutoMazes, "AutoMazes.py")
		AutoMazes.run_once()
		rounds = rounds + 1
		now = num_items(Items.Gold)
		if now <= last:
			stall = stall + 1
		else:
			stall = 0
		last = now
		if stall >= STALL_LIMITS[Items.Gold]:
			quick_print("AutoMazes.py stalled, gold", now, "/", target)
			return False
	return True


def farm(item, target, u, level):
	entry = PRODUCERS[item]
	mod = entry[1]
	name = entry[0]
	if item == Items.Gold:
		return farm_gold(target, u, level)
	if item == Items.Pumpkin:
		ensure_carrots_for_pumpkins(u, level)
	return run_with(mod, name, item, target, STALL_LIMITS[item], u, level)


def main():
	report_pending(True)
	while True:
		if buy_affordable():
			report_pending(False)
		u, cost = choose_target()
		if u == None:
			quick_print("no farmable upgrade left (all maxed or blocked)")
			break
		level = num_unlocked(u)
		quick_print("next upgrade", u, "level", level, "gap", upgrade_gap(cost))
		# 一次只推进一种资源，随后立刻回到循环开头重新检查科技树
		worked = False
		for item in FARM_ORDER:
			if item in cost and num_items(item) < cost[item]:
				worked = True
				if farm(item, cost[item], u, level) == False:
					quick_print("farming failed, skip", u)
					blocked.append(u)
				break
		if worked == False:
			# 价格表里没有可生产的缺口（异常状态），别让外层循环空转
			quick_print("no farmable item in cost, skip", u)
			blocked.append(u)


if __name__ == "__main__":
	main()
