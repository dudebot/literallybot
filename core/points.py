def get_points(bot, user) -> int:
    return bot.config.get_user(user, "points", 0)


def add_points(bot, user, amount: int) -> int:
    def adjust(document):
        document["points"] = document.get("points", 0) + amount
        return document["points"]
    return bot.config.update_user(user, adjust)


def set_points(bot, user, amount: int) -> int:
    def assign(document):
        document["points"] = amount
        return amount
    return bot.config.update_user(user, assign)
