"""Two robots fight, and nobody steers them: each player writes a small
program before. The blockchain runs both programs, one command after the
other, until a robot is broken or the time is over.

A program is a list of bytes: a command, and for some a number after it."""

from enum import Enum
from typing import Annotated

from suncoil import (
    Address, AnyAccount, Init, Max, Mut, Payer, Seed, Signer, account, close_account, i64, instruction, require,
    struct, transfer_lamports, u8, u64,
)

FIELD: i64 = 16  # both coordinates go from 0 to 15
STEPS: u64 = 40  # commands of each robot in one transaction
MAX_STEPS: u64 = 400
RANGE: i64 = 5

Code = Annotated[bytes, Max(64)]


class Command(Enum):
    WAIT = 0
    PUSH = 1  # the next byte
    ADD = 2
    SUBTRACT = 3
    SWAP = 4  # the last two values
    COPY = 5  # the last value
    JUMP = 6  # to the place in the next byte
    JUMP_IF = 7  # the same, if the last value is above zero
    MY_PLACE = 8  # x, then y
    ENEMY_PLACE = 9
    ENERGY = 10
    MOVE = 11  # takes a direction: 0 up, 1 right, 2 down, 3 left
    SHOOT = 12  # hits an enemy that is close enough
    REST = 13  # more energy


@struct
class Robot:
    x: i64
    y: i64
    stack: Annotated[list[i64], Max(8)]
    health: i64 = 10
    energy: i64 = 10
    place: u64 = 0  # in the code

    def distance(self, other: "Robot") -> i64:
        return abs(self.x - other.x) + abs(self.y - other.y)

    def pop(self) -> i64:
        """An empty stack gives zeros, so no program can crash."""
        return self.stack.pop() if self.stack else 0

    def push(self, value: i64) -> None:
        """A full stack forgets its first value."""
        if len(self.stack) == 8:
            del self.stack[0]
        self.stack.append(max(-1000, min(1000, value)))

    def next_byte(self, code: Code) -> u8:
        """After the last byte comes the first one."""
        value = code[self.place % len(code)]
        self.place = (self.place + 1) % len(code)
        return value

    def move(self, direction: i64) -> None:
        if self.energy < 1:
            return
        self.energy -= 1
        match direction % 4:
            case 0:
                self.y -= 1
            case 1:
                self.x += 1
            case 2:
                self.y += 1
            case _:
                self.x -= 1
        self.x = max(0, min(FIELD - 1, self.x))
        self.y = max(0, min(FIELD - 1, self.y))


@account
class Fight:
    first: Address
    id: u64
    bet: u64
    first_code: Code
    second: Address | None
    second_code: Code
    robots: Annotated[list[Robot], Max(2)]
    steps: u64

    def seeds(self) -> tuple[Seed, ...]:
        return ("fight", self.first, self.id)

    def step(self, number: u64) -> None:
        """One command of a robot."""
        code = self.first_code if number == 0 else self.second_code
        enemy = self.robots[1 - number]
        robot = self.robots[number]
        is_near = robot.distance(enemy) <= RANGE
        byte = robot.next_byte(code)
        if byte > 13:
            return  # not a command: the robot thinks for a moment
        match Command(byte):
            case Command.WAIT:
                pass
            case Command.PUSH:
                robot.push(i64(robot.next_byte(code)))
            case Command.ADD:
                robot.push(robot.pop() + robot.pop())
            case Command.SUBTRACT:
                last = robot.pop()
                robot.push(robot.pop() - last)
            case Command.SWAP:
                last, before = robot.pop(), robot.pop()
                robot.push(last)
                robot.push(before)
            case Command.COPY:
                last = robot.pop()
                robot.push(last)
                robot.push(last)
            case Command.JUMP:
                robot.place = u64(robot.next_byte(code)) % len(code)
            case Command.JUMP_IF:
                target = u64(robot.next_byte(code)) % len(code)
                if robot.pop() > 0:
                    robot.place = target
            case Command.MY_PLACE:
                robot.push(robot.x)
                robot.push(robot.y)
            case Command.ENEMY_PLACE:
                robot.push(enemy.x)
                robot.push(enemy.y)
            case Command.ENERGY:
                robot.push(robot.energy)
            case Command.MOVE:
                robot.move(robot.pop())
            case Command.SHOOT:
                if robot.energy >= 3:
                    robot.energy -= 3
                    if is_near:
                        self.robots[1 - number].health -= 2
            case Command.REST:
                robot.energy = min(robot.energy + 2, 20)

    @property
    def winner(self) -> Address | None:
        """None is a draw."""
        first, second = self.robots
        if first.health == second.health:
            return None
        return self.first if first.health > second.health else self.second


@instruction
def challenge(first: Payer, fight: Init[Fight], id: u64, bet: u64, code: Code) -> None:
    """The code is public, so the second player can prepare for it. Only
    challenge with a program that is good against many others."""
    require(condition=len(code) > 0, message="a program is missing")
    fight.first = first.key
    fight.id = id
    fight.bet = bet
    fight.first_code = code
    transfer_lamports(source=first, target=fight, amount=bet)


@instruction
def join(second: Mut[Signer], fight: Mut[Fight], bet: u64, code: Code) -> None:
    require(condition=fight.second is None, message="there are two players already")
    require(condition=fight.bet == bet, message="another bet")
    require(condition=len(code) > 0, message="a program is missing")
    fight.second = second.key
    fight.second_code = code
    fight.robots = [Robot(x=2, y=2, stack=[]), Robot(x=FIELD - 3, y=FIELD - 3, stack=[])]
    transfer_lamports(source=second, target=fight, amount=bet)


@instruction
def run(fight: Mut[Fight], first: Mut[AnyAccount], second: Mut[AnyAccount]) -> bool:
    """Runs the next commands. Anybody can send this. Returns True, and pays,
    when the fight is over."""
    require(condition=first.key == fight.first and second.key == fight.second, message="wrong players")
    is_over = False
    for _ in range(STEPS):
        fight.step(0)
        fight.step(1)
        fight.steps += 1
        is_over = fight.steps >= MAX_STEPS or any(robot.health <= 0 for robot in fight.robots)
        if is_over:
            break
    for name, robot in zip(("first", "second"), fight.robots):
        print(f"{name}: at {robot.x}, {robot.y}, health {robot.health}, energy {robot.energy}")
    if not is_over:
        return False

    winner = fight.winner
    if winner is None:
        transfer_lamports(source=fight, target=first, amount=fight.bet)
        transfer_lamports(source=fight, target=second, amount=fight.bet)
    elif winner == first.key:
        transfer_lamports(source=fight, target=first, amount=2 * fight.bet)
    else:
        transfer_lamports(source=fight, target=second, amount=2 * fight.bet)
    close_account(account=fight, target=first)
    return True


@instruction
def cancel(first: Mut[Signer], fight: Mut[Fight]) -> None:
    """While nobody has joined."""
    require(condition=fight.first == first.key, message="not your fight")
    require(condition=fight.second is None, message="the fight has begun")
    close_account(account=fight, target=first)
