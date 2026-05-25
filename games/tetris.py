"""Tetris — classic falling-block puzzle, controlled by on-floor jump pads.

The top portion of the floor is the playfield (10 cols wide x 25 rows tall).
The bottom five rows are split into four jump pads: LEFT, ROTATE, DROP,
RIGHT. Step on a pad to act on the falling piece. Hold LEFT or RIGHT to
auto-repeat the move. Clear lines for points; reach 1000 to win. If the
stack reaches the top, the round ends.

Layout (col, row), looking at the floor in code coordinates:

    rows  0..24   playfield (10 wide, centered between walls)
    rows 25       bottom shelf
    row  26       gap
    rows 27..32   four jump pads, each 4 cols wide

    cols  0..3    LEFT pad        (blue)
    cols  4..7    ROTATE pad      (purple)
    cols  8..11   DROP pad        (orange)
    cols 12..15   RIGHT pad       (green)
"""
from __future__ import annotations

import random
from typing import List, Optional, Tuple

from stepmatrix import glyphs
from stepmatrix.framebuffer import Framebuffer
from stepmatrix.game import Game, GameContext, RoundResult
from stepmatrix.input import InputState
from stepmatrix.platforms.base import DisplayBackend


Color = Tuple[int, int, int]
Cell = Tuple[int, int]


# ── Playfield layout ───────────────────────────────────────────────────────
PF_COL_MIN = 3
PF_COL_MAX = 12      # inclusive; 10 columns wide
PF_ROW_MIN = 0
PF_ROW_MAX = 24      # inclusive; 25 rows tall
PF_W = PF_COL_MAX - PF_COL_MIN + 1
PF_H = PF_ROW_MAX - PF_ROW_MIN + 1

WALL_LEFT_COL = PF_COL_MIN - 1     # 2
WALL_RIGHT_COL = PF_COL_MAX + 1    # 13
WALL_BOTTOM_ROW = PF_ROW_MAX + 1   # 25

# ── Jump-pad layout ────────────────────────────────────────────────────────
CTRL_ROW_MIN = 27
CTRL_ROW_MAX = 32

ZONE_LEFT = (0, 3)
ZONE_ROT = (4, 7)
ZONE_DROP = (8, 11)
ZONE_RIGHT = (12, 15)

ZONE_COLORS: dict[Tuple[int, int], Color] = {
    ZONE_LEFT: (40, 130, 240),
    ZONE_ROT: (170, 80, 230),
    ZONE_DROP: (240, 140, 30),
    ZONE_RIGHT: (40, 210, 110),
}

WALL_COLOR: Color = (45, 45, 75)


# ── Tetromino shapes ───────────────────────────────────────────────────────
# Each piece has four rotation states (Super Rotation System-ish, simplified).
# Each state is a list of (col_offset, row_offset) cells within a 4x4 box.
TETROMINOS: dict[str, dict] = {
    "I": {
        "color": (0, 220, 240),
        "rotations": [
            [(0, 1), (1, 1), (2, 1), (3, 1)],
            [(2, 0), (2, 1), (2, 2), (2, 3)],
            [(0, 2), (1, 2), (2, 2), (3, 2)],
            [(1, 0), (1, 1), (1, 2), (1, 3)],
        ],
    },
    "O": {
        "color": (240, 220, 0),
        "rotations": [[(1, 0), (2, 0), (1, 1), (2, 1)]] * 4,
    },
    "T": {
        "color": (180, 80, 220),
        "rotations": [
            [(0, 1), (1, 1), (2, 1), (1, 0)],
            [(1, 0), (1, 1), (1, 2), (2, 1)],
            [(0, 1), (1, 1), (2, 1), (1, 2)],
            [(1, 0), (1, 1), (1, 2), (0, 1)],
        ],
    },
    "S": {
        "color": (0, 220, 80),
        "rotations": [
            [(1, 0), (2, 0), (0, 1), (1, 1)],
            [(1, 0), (1, 1), (2, 1), (2, 2)],
            [(1, 1), (2, 1), (0, 2), (1, 2)],
            [(0, 0), (0, 1), (1, 1), (1, 2)],
        ],
    },
    "Z": {
        "color": (240, 50, 50),
        "rotations": [
            [(0, 0), (1, 0), (1, 1), (2, 1)],
            [(2, 0), (1, 1), (2, 1), (1, 2)],
            [(0, 1), (1, 1), (1, 2), (2, 2)],
            [(1, 0), (0, 1), (1, 1), (0, 2)],
        ],
    },
    "L": {
        "color": (240, 140, 0),
        "rotations": [
            [(0, 1), (1, 1), (2, 1), (2, 0)],
            [(1, 0), (1, 1), (1, 2), (2, 2)],
            [(0, 2), (0, 1), (1, 1), (2, 1)],
            [(0, 0), (1, 0), (1, 1), (1, 2)],
        ],
    },
    "J": {
        "color": (40, 100, 240),
        "rotations": [
            [(0, 0), (0, 1), (1, 1), (2, 1)],
            [(1, 0), (2, 0), (1, 1), (1, 2)],
            [(0, 1), (1, 1), (2, 1), (2, 2)],
            [(1, 0), (1, 1), (0, 2), (1, 2)],
        ],
    },
}

PIECE_NAMES: tuple[str, ...] = tuple(TETROMINOS.keys())


# ── Falling-speed pacing ───────────────────────────────────────────────────
START_FALL_S = 0.85      # seconds per row at level 1
MIN_FALL_S = 0.10        # speed cap
SOFT_DROP_S = 0.05       # gravity period while DROP pad is held
LEVEL_LINES = 5          # +1 level every N cleared lines
LEVEL_SPEED_FACTOR = 0.85   # fall period multiplied by this each level

# ── Scoring ────────────────────────────────────────────────────────────────
LINE_SCORES: dict[int, int] = {1: 100, 2: 300, 3: 500, 4: 800}
HARD_DROP_POINTS_PER_ROW = 2
SOFT_DROP_POINTS_PER_ROW = 1
WIN_SCORE = 1000

# ── Endcard ────────────────────────────────────────────────────────────────
ENDCARD_HOLD_S = 6.0     # how long to hold the win/lose card before restarting

# ── Auto-repeat (Delayed Auto Shift / Auto Repeat Rate) for LEFT/RIGHT ────
DAS_S = 0.22             # initial delay before auto-repeat kicks in
ARR_S = 0.07             # repeat interval once DAS elapses


class Tetris(Game):

    NAME = "Tetris"
    SUBTITLE = "Jump LEFT / ROT / DROP / RIGHT to steer the piece"
    SELECTOR_COLOR = (0, 220, 240)
    PLAYERS_PER_ROUND = 1
    SUPPORTS_TOURNAMENT = True
    PER_PLAYER_SECTOR = False

    def __init__(self, ctx: GameContext) -> None:
        super().__init__(ctx)
        self._done = False
        self._rng = random.Random()
        # Board[row][col] is the locked colour at that cell, or None if empty.
        self._board: List[List[Optional[Color]]] = [
            [None] * PF_W for _ in range(PF_H)
        ]
        self._piece: str = self._random_piece()
        self._next_piece: str = self._random_piece()
        self._piece_rot: int = 0
        self._piece_col: int = PF_W // 2 - 2
        self._piece_row: int = 0
        self._fall_acc: float = 0.0
        self._fall_period: float = START_FALL_S
        self._game_over: bool = False
        self._won: bool = False
        self._score: int = 0
        self._lines: int = 0
        self._level: int = 1
        self._end_anim_t: float = 0.0
        # Auto-repeat timers. Negative = still inside DAS window; once they
        # cross zero we fire a move and subtract ARR_S.
        self._das_left: float = 0.0
        self._das_right: float = 0.0
        self._left_held: bool = False
        self._right_held: bool = False

    # ── piece helpers ────────────────────────────────────────────────────
    def _random_piece(self) -> str:
        return self._rng.choice(PIECE_NAMES)

    def _piece_cells(self, name: str, rot: int) -> List[Cell]:
        return TETROMINOS[name]["rotations"][rot % 4]

    def _piece_color(self, name: str) -> Color:
        return TETROMINOS[name]["color"]

    def _spawn_piece(self) -> None:
        """Pull the next piece in, prep a new one. Sets game-over on collision."""
        self._piece = self._next_piece
        self._next_piece = self._random_piece()
        self._piece_rot = 0
        self._piece_col = PF_W // 2 - 2
        self._piece_row = 0
        if self._collides(self._piece, self._piece_rot,
                          self._piece_col, self._piece_row):
            self._game_over = True

    # ── collision + movement ─────────────────────────────────────────────
    def _collides(self, name: str, rot: int, col: int, row: int) -> bool:
        for (dc, dr) in self._piece_cells(name, rot):
            c = col + dc
            r = row + dr
            if c < 0 or c >= PF_W or r < 0 or r >= PF_H:
                return True
            if self._board[r][c] is not None:
                return True
        return False

    def _try_move(self, dc: int, dr: int) -> bool:
        new_c = self._piece_col + dc
        new_r = self._piece_row + dr
        if self._collides(self._piece, self._piece_rot, new_c, new_r):
            return False
        self._piece_col = new_c
        self._piece_row = new_r
        return True

    def _try_rotate(self, step: int) -> bool:
        new_rot = (self._piece_rot + step) % 4
        # Simple wall kicks: try the rotated piece at horizontal offsets.
        for kick in (0, -1, 1, -2, 2):
            if not self._collides(self._piece, new_rot,
                                  self._piece_col + kick, self._piece_row):
                self._piece_rot = new_rot
                self._piece_col += kick
                return True
        return False

    def _hard_drop(self) -> int:
        rows = 0
        while not self._collides(self._piece, self._piece_rot,
                                 self._piece_col, self._piece_row + 1):
            self._piece_row += 1
            rows += 1
        self._score += rows * HARD_DROP_POINTS_PER_ROW
        self._lock_piece()
        return rows

    def _lock_piece(self) -> None:
        color = self._piece_color(self._piece)
        for (dc, dr) in self._piece_cells(self._piece, self._piece_rot):
            c = self._piece_col + dc
            r = self._piece_row + dr
            if 0 <= r < PF_H and 0 <= c < PF_W:
                self._board[r][c] = color
        cleared = self._clear_lines()
        if cleared:
            self._score += LINE_SCORES.get(cleared, 0) * self._level
            self._lines += cleared
            new_level = 1 + self._lines // LEVEL_LINES
            if new_level != self._level:
                self._level = new_level
                self._fall_period = max(
                    MIN_FALL_S,
                    START_FALL_S * (LEVEL_SPEED_FACTOR ** (self._level - 1)),
                )
        if self._score >= WIN_SCORE:
            self._won = True
            self._game_over = True
            return
        self._spawn_piece()

    def _clear_lines(self) -> int:
        new_board = [row for row in self._board if any(cell is None for cell in row)]
        cleared = PF_H - len(new_board)
        for _ in range(cleared):
            new_board.insert(0, [None] * PF_W)
        self._board = new_board
        return cleared

    def _tick_gravity(self) -> None:
        if not self._try_move(0, 1):
            self._lock_piece()
        else:
            # Soft-drop bonus: each gravity-step while DROP is held gives 1pt.
            if getattr(self, "_soft_dropping", False):
                self._score += SOFT_DROP_POINTS_PER_ROW

    # ── jump-pad input ───────────────────────────────────────────────────
    @staticmethod
    def _zone_active(
        zone: Tuple[int, int],
        source,
    ) -> bool:
        c0, c1 = zone
        for c in range(c0, c1 + 1):
            for r in range(CTRL_ROW_MIN, CTRL_ROW_MAX + 1):
                if (c, r) in source:
                    return True
        return False

    def _handle_input(self, dt: float, inp: InputState) -> None:
        # One-shot actions: rotate and hard-drop fire only on a fresh step.
        if self._zone_active(ZONE_ROT, inp.entered):
            self._try_rotate(1)
        if self._zone_active(ZONE_DROP, inp.entered):
            self._hard_drop()

        # LEFT / RIGHT: instant on entry, then DAS -> ARR while held.
        left_now = self._zone_active(ZONE_LEFT, inp.pressed)
        right_now = self._zone_active(ZONE_RIGHT, inp.pressed)

        if left_now and not self._left_held:
            self._try_move(-1, 0)
            self._das_left = -DAS_S
        if right_now and not self._right_held:
            self._try_move(1, 0)
            self._das_right = -DAS_S

        if left_now:
            self._das_left += dt
            while self._das_left >= 0.0:
                if not self._try_move(-1, 0):
                    break
                self._das_left -= ARR_S
        else:
            self._das_left = 0.0

        if right_now:
            self._das_right += dt
            while self._das_right >= 0.0:
                if not self._try_move(1, 0):
                    break
                self._das_right -= ARR_S
        else:
            self._das_right = 0.0

        self._left_held = left_now
        self._right_held = right_now

    def update(self, dt: float, inp: InputState) -> None:
        self._last_pressed = inp.pressed
        if self._game_over:
            # Hold the endcard for ENDCARD_HOLD_S before the host restarts.
            self._end_anim_t += dt
            if self._end_anim_t >= ENDCARD_HOLD_S:
                self._done = True
            return

        self._handle_input(dt, inp)

        # Soft drop: while DROP is held the piece falls much faster.
        effective_period = self._fall_period
        self._soft_dropping = self._zone_active(ZONE_DROP, inp.pressed)
        if self._soft_dropping:
            effective_period = SOFT_DROP_S

        self._fall_acc += dt
        while self._fall_acc >= effective_period and not self._game_over:
            self._fall_acc -= effective_period
            self._tick_gravity()

    # ── rendering ────────────────────────────────────────────────────────
    @staticmethod
    def _dim(color: Color, factor: float) -> Color:
        return (
            int(color[0] * factor),
            int(color[1] * factor),
            int(color[2] * factor),
        )

    def _ghost_row(self) -> int:
        r = self._piece_row
        while not self._collides(self._piece, self._piece_rot,
                                 self._piece_col, r + 1):
            r += 1
        return r

    def _render_walls(self, fb: Framebuffer) -> None:
        for r in range(PF_ROW_MIN, PF_ROW_MAX + 1):
            fb.set(WALL_LEFT_COL, r, WALL_COLOR)
            fb.set(WALL_RIGHT_COL, r, WALL_COLOR)
        for c in range(WALL_LEFT_COL, WALL_RIGHT_COL + 1):
            fb.set(c, WALL_BOTTOM_ROW, WALL_COLOR)

    def _render_board(self, fb: Framebuffer) -> None:
        for r in range(PF_H):
            for c in range(PF_W):
                cell = self._board[r][c]
                if cell is not None:
                    fb.set(PF_COL_MIN + c, PF_ROW_MIN + r, cell)

    def _render_piece(self, fb: Framebuffer) -> None:
        if self._game_over:
            return
        cells = self._piece_cells(self._piece, self._piece_rot)
        color = self._piece_color(self._piece)
        ghost_r = self._ghost_row()
        if ghost_r != self._piece_row:
            ghost_color = self._dim(color, 0.22)
            for (dc, dr) in cells:
                fb.set(PF_COL_MIN + self._piece_col + dc,
                       PF_ROW_MIN + ghost_r + dr,
                       ghost_color)
        for (dc, dr) in cells:
            fb.set(PF_COL_MIN + self._piece_col + dc,
                   PF_ROW_MIN + self._piece_row + dr,
                   color)

    def _render_controls(self, fb: Framebuffer, inp_pressed) -> None:
        for zone, color in ZONE_COLORS.items():
            c0, c1 = zone
            is_active = inp_pressed is not None and self._zone_active(zone, inp_pressed)
            interior = self._dim(color, 0.55 if is_active else 0.18)
            for c in range(c0, c1 + 1):
                for r in range(CTRL_ROW_MIN, CTRL_ROW_MAX + 1):
                    edge = (c == c0 or c == c1
                            or r == CTRL_ROW_MIN or r == CTRL_ROW_MAX)
                    fb.set(c, r, color if edge else interior)

    def _render_endcard(self, fb: Framebuffer) -> None:
        """Cup + score for a win, dimmed board + flashing border for a loss."""
        if self._won:
            # Trophy cup centered in the upper half of the playfield.
            cup_h, cup_w = glyphs.glyph_size(glyphs.CUP)
            top = max(0, (PF_ROW_MAX - cup_h) // 2 - 4)
            left = max(0, (self.ctx.cols - cup_w) // 2)
            glyphs.draw_glyph(fb, glyphs.CUP, top, left, (255, 215, 0))
            # Score digits centered below the cup along the row axis.
            glyphs.draw_text_centered(
                fb, str(self._score), (0, 255, 120),
                scale=1, spacing=1, y_offset=cup_h // 2 + 3,
            )
        else:
            # Loss: keep the locked board visible but flash a red frame.
            phase = int(self._end_anim_t * 4) % 2 == 0
            color = (200, 30, 30) if phase else (60, 0, 0)
            for c in range(self.ctx.cols):
                fb.set(c, 0, color)
                fb.set(c, PF_ROW_MAX, color)
            for r in range(PF_ROW_MIN, PF_ROW_MAX + 1):
                fb.set(WALL_LEFT_COL, r, color)
                fb.set(WALL_RIGHT_COL, r, color)
            glyphs.draw_text_centered(
                fb, str(self._score), (255, 80, 80),
                scale=1, spacing=1, y_offset=-2,
            )

    def render(self, fb: Framebuffer) -> None:
        fb.clear()
        self._render_walls(fb)
        self._render_board(fb)
        self._render_piece(fb)
        # render() does not receive InputState, so the controls draw with
        # their idle palette here. update() saves the latest pressed set so
        # we can highlight whichever zone is currently held.
        self._render_controls(fb, getattr(self, "_last_pressed", None))
        if self._game_over:
            self._render_endcard(fb)

    # ── TV display ───────────────────────────────────────────────────────
    def render_tv(self, surface: DisplayBackend) -> None:
        w, h = surface.size()
        surface.fill((6, 8, 18))

        surface.draw_text(
            "TETRIS",
            (w // 2, int(h * 0.10)),
            color=(0, 220, 240),
            size=max(34, h // 12),
            center=True,
        )

        if self._won:
            status_text = "YOU WIN!"
            status_color = (0, 255, 120)
        elif self._game_over:
            status_text = "GAME OVER"
            status_color = (255, 80, 80)
        else:
            status_text = f"Level {self._level}"
            status_color = (200, 200, 230)

        surface.draw_text(
            status_text,
            (w // 2, int(h * 0.26)),
            color=status_color,
            size=max(22, h // 18),
            center=True,
        )

        surface.draw_text(
            f"Score   {self._score}",
            (w // 2, int(h * 0.50)),
            color=(255, 220, 0),
            size=max(54, h // 7),
            center=True,
        )

        surface.draw_text(
            f"Lines   {self._lines}",
            (w // 2, int(h * 0.72)),
            color=(180, 200, 220),
            size=max(22, h // 18),
            center=True,
        )

        surface.draw_text(
            f"Next: {self._next_piece}",
            (w // 2, int(h * 0.88)),
            color=(160, 160, 200),
            size=max(18, h // 24),
            center=True,
        )

    def on_exit(self) -> RoundResult:
        return RoundResult(scores={1: self._score})

    @property
    def finished(self) -> bool:
        return self._done
