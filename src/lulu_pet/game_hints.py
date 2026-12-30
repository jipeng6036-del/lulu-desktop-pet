"""Short lines for a small play area, using the same controls and rules."""

from lulu_pet.minigames import RhythmPhase
from lulu_pet.precision_roll import RollPhase


def roll_hint(game, keyboard, *, short):
    if game.phase == RollPhase.RESULTS:
        return "整颗停在框里\n才算得分" if short else "整颗停在框里才得分。"
    side = "左" if game.lane.direction > 0 else "右"
    if game.phase == RollPhase.AIM:
        if not game.keyboard_aim:
            return (f"往{side}拉得越远\n力道越大\n未过白线松手\n不计次数" if short else
                    f"往{side}拉，拉得越远力越大。\n未过白线松手，不计次数。")
        power = round(game.power*100)
        if not keyboard:
            return (f"已保留 {power}%\n点噜噜或拖橘子\n继续瞄准" if short else
                    f"已保留 {power}% 力道。\n点噜噜或拖橘子继续。")
        if short:
            release = "按空格出手" if game.pull >= game.minimum_pull else "加力过白线\n再按空格出手"
            return f"力道 {power}%\n↑ 加力  ↓ 减力\n{release}"
        return (f"力道 {power}% · ↑ 加力  ↓ 减力\n"
                + ("按空格出手。" if game.pull >= game.minimum_pull else "加力过白线再出手。"))
    if game.phase == RollPhase.ROLL:
        power = round(game.power*100)
        return (f"力道 {power}%\n等橘子停稳\n再看结果" if short else
                f"这一球用了 {power}% 力道。\n等橘子停稳再看结果。")
    if game.phase == RollPhase.FEEDBACK:
        if game.hit:
            return "整颗停在框里\n得一分！" if short else "整颗橘子都在框里，得一分！"
        if game.stop_offset < 0:
            return "还差一点\n橘子没滚够远" if short else "还差一点，橘子没滚够远。"
        return "力道大了些\n橘子滚过了框" if short else "力道大了些，橘子滚过了框。"
    if short:
        controls = "\n↑↓ 调力\n空格出手" if keyboard else ""
        return f"往{side}拉再松手\n整颗停框内得分{controls}"
    return (f"往{side}拉再松手，整颗进框。\n↑↓ 调力，空格出手。" if keyboard else
            f"把橘子往{side}拉，再松手。\n整颗停在蓝框里才得分。")


def rhythm_hint(game, keyboard, beat, *, short):
    if game.phase == RhythmPhase.DEMO:
        if beat is None:
            return "先看噜噜抬掌\n记住间隔" if short else "先看噜噜抬掌，记住间隔。"
        return f"第 {beat} 拍\n先看示范" if short else f"第 {beat} 拍 · 先看示范"
    if game.phase == RhythmPhase.INPUT:
        if keyboard:
            return "跟着节拍\n点掌心或按空格" if short else "跟着节拍点掌心或按空格。"
        if short:
            return "继续点掌心\n保持刚才的节奏" if game.hits else "点掌心开始\n跟着刚才的节奏"
        return "继续点掌心，保持刚才的节奏。" if game.hits else "点掌心开始，跟着刚才的节奏。"
    if game.phase == RhythmPhase.NEXT:
        return "下一轮马上开始" if short else "下一轮马上开始。"
    if game.phase == RhythmPhase.MISSED:
        if game.retry_available:
            return "再看一遍示范" if short else "再看一遍示范吧。"
        return "从两拍重新来" if short else "可以从两拍重新来。"
    return "最后一轮完成啦" if short else "最后一轮完成了。"
