"""游戏插件接口（需求 6.3）：BaseGame 抽象 + 注册表。

模块化约束：
- 新增游戏 = 新建文件实现 BaseGame + @register_game，不改调度器/前端路由。
- 引擎是**纯同步、零 IO**的状态机：不碰数据库/网络/时钟，只产出"效果清单"
  （发牌/扣款/系统消息/结算……），由 service 统一落库与推送——规则与持久化
  彻底分离，引擎可独立单测。
- 程序负责规则与随机数；AI 只负责说话（commentary），不参与规则判定。

效果（effect）词表，service 按序消费：
  round   写 game_rounds 审计          {"actor","action","params","result"}
  tx      即时流水（如下注扣款）        {"type","amount","description"}
  settle  结果级结算（幂等入账）        {"outcome","payout","summary","event_payload","finish"}
  refund  放弃退款（同 settle 幂等）    {"summary","amount","event_payload"}
  system  游戏系统消息进聊天流          {"text"}
  memory  结果级记忆（仅终局）          {"content","importance"}
  comment 她的台词事件名                {"event"}
"""
from abc import ABC, abstractmethod

GAME_REGISTRY: dict = {}


class GameError(Exception):
    """带错误码的游戏异常；message 面向用户可直显。"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def register_game(cls):
    """类装饰器：按 game_type 注册引擎。"""
    GAME_REGISTRY[cls.game_type] = cls
    return cls


def create_game(game_type: str) -> "BaseGame":
    cls = GAME_REGISTRY.get(game_type)
    if cls is None:
        raise GameError("unknown_game", f"未知游戏类型 {game_type}")
    return cls()


class BaseGame(ABC):
    game_type = "base"
    display_name = "未命名游戏"

    # ---- 生命周期：每局一个引擎实例 ----
    @abstractmethod
    def new_round(self, bet_min: int, bet_max: int) -> list[dict]:
        """进入下注阶段。"""

    @abstractmethod
    def place_bet(self, amount: int, balance: int) -> list[dict]:
        """校验并接受下注、发牌。balance 由 service 传入（引擎不查库）。"""

    @abstractmethod
    def act(self, action: str, balance: int, params: dict | None = None) -> list[dict]:
        """玩家动作（hit/stand/double...；卡战另带 params，见 G2 §4）。
        可能直接终局或转入庄家回合。"""

    @abstractmethod
    def dealer_should_act(self) -> bool:
        """庄家回合是否还要继续（service 据此决定是否再调 dealer_draw）。"""

    def dealer_draw(self) -> list[dict]:
        """庄家抽一张牌；达到停牌线/爆牌时结算。
        21点 形状的遗留接口：泛化后（G2 §4）分发走 apply_dealer_decision，
        新游戏无需实现本方法（默认不可用），21点 覆盖它。"""
        raise NotImplementedError("该游戏未实现 dealer_draw，走 apply_dealer_decision")

    # ---- 她的决策协议（G2 §4 泛化，2026-08-30）----
    # 21点 默认实现完全兼容旧行为；新游戏（卡战等）覆盖三个方法即可接入
    # 任意决策形状，GameService 庄家循环不感知具体游戏。
    def is_dealer_decision_legal(self, decision: dict) -> bool:
        """决策 dict 是否形状合法（游戏规则层面的合法性由引擎另行校验，
        非法决策同样视为非法 → fallback）。默认：21点二选一。"""
        return isinstance(decision, dict) and decision.get("action") in ("hit", "stand")

    def apply_dealer_decision(self, decision: dict) -> list[dict]:
        """执行她的决策，产出效果清单。默认：21点的 hit/stand 映射。"""
        if decision.get("action") == "hit":
            return self.dealer_draw()
        return self.dealer_stand()

    def dealer_fallback_decision(self) -> dict:
        """LLM 缺席/超时/非法时的规则兜底决策。默认：探测 21点 式 rule_says_hit。"""
        fn = getattr(self, "rule_says_hit", None)
        try:
            if fn and fn():
                return {"action": "hit"}
        except Exception:  # noqa: BLE001
            pass
        return {"action": "stand"}

    @abstractmethod
    def abandon(self) -> list[dict]:
        """放弃=退款（≠认输）。幂等：终态后抛 GameError 或返回空。"""

    # ---- 状态对外 ----
    @abstractmethod
    def state_payload(self, balance: int) -> dict:
        """前端渲染快照（balance 由 service 注入）。"""

    @abstractmethod
    def state_text(self) -> str:
        """给 AI 看的文字牌面（聊天注入/台词上下文）。"""

    @abstractmethod
    def to_snapshot(self) -> dict:
        """持久化快照（JSON 可序列化），崩溃恢复用。"""

    @classmethod
    @abstractmethod
    def from_snapshot(cls, snap: dict) -> "BaseGame":
        """从快照重建引擎。"""

    @property
    @abstractmethod
    def phase(self) -> str:
        """betting / player_turn / dealer_turn / settled / abandoned"""

    @property
    @abstractmethod
    def is_active(self) -> bool:
        """未到终态。"""

    @property
    @abstractmethod
    def db_bet(self) -> int:
        """当前押注（落库用）。"""
