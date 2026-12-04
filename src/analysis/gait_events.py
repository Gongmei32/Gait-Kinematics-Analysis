
from typing import Optional


class GaitEventTracker:
    """
    Estimates gait phase timing from STANCE/SWING transitions.

    Important:
    These are kinematic estimates based on the application's
    knee-angle state detector. They are not force-plate-confirmed
    or clinically validated gait events.
    """

    def __init__(self, max_frame_gap: float = 0.25):
        self.max_frame_gap = max_frame_gap
        self.reset()

    def reset(
        self,
        timestamp: Optional[float] = None,
        left_state: str = "STANCE",
        right_state: str = "STANCE",
    ):
        self.previous_time = timestamp
        self.previous_left = left_state
        self.previous_right = right_state

        self.left_stance_start = (
            timestamp if left_state == "STANCE" else None
        )
        self.right_stance_start = (
            timestamp if right_state == "STANCE" else None
        )

        self.left_swing_start = None
        self.right_swing_start = None

        self.left_stance_duration = None
        self.right_stance_duration = None
        self.left_swing_duration = None
        self.right_swing_duration = None
        self.left_stride_duration = None
        self.right_stride_duration = None

        self.double_support_duration = 0.0

    @staticmethod
    def _round(value):
        return round(value, 3) if value is not None else None

    def snapshot(self):
        return {
            "L_Stance_Duration_Sec": self._round(
                self.left_stance_duration
            ),
            "L_Swing_Duration_Sec": self._round(
                self.left_swing_duration
            ),
            "L_Stride_Duration_Sec": self._round(
                self.left_stride_duration
            ),
            "R_Stance_Duration_Sec": self._round(
                self.right_stance_duration
            ),
            "R_Swing_Duration_Sec": self._round(
                self.right_swing_duration
            ),
            "R_Stride_Duration_Sec": self._round(
                self.right_stride_duration
            ),
            "Double_Support_Duration_Sec": self._round(
                self.double_support_duration
            ),
        }

    def update(
        self,
        timestamp: float,
        left_state: str,
        right_state: str,
    ) -> dict:

        if left_state not in ("STANCE", "SWING"):
            return self.snapshot()

        if right_state not in ("STANCE", "SWING"):
            return self.snapshot()

        if self.previous_time is None:
            self.reset(timestamp, left_state, right_state)
            return self.snapshot()

        dt = timestamp - self.previous_time

        # Reject invalid timestamps and long inference gaps.
        # Reinitialise the timing baseline rather than measuring
        # across an interval where gait events may have been missed.
        if dt <= 0.0 or dt > self.max_frame_gap:
            self.reset(timestamp, left_state, right_state)
            return self.snapshot()

        # Accumulate estimated double-support time.
        if (
            self.previous_left == "STANCE"
            and self.previous_right == "STANCE"
        ):
            self.double_support_duration += dt

        # LEFT LEG: STANCE -> SWING
        if (
            self.previous_left == "STANCE"
            and left_state == "SWING"
        ):
            if self.left_stance_start is not None:
                self.left_stance_duration = (
                    timestamp - self.left_stance_start
                )

            self.left_swing_start = timestamp

        # LEFT LEG: SWING -> STANCE
        elif (
            self.previous_left == "SWING"
            and left_state == "STANCE"
        ):
            if self.left_swing_start is not None:
                self.left_swing_duration = (
                    timestamp - self.left_swing_start
                )

            if self.left_stance_start is not None:
                self.left_stride_duration = (
                    timestamp - self.left_stance_start
                )

            self.left_stance_start = timestamp
            self.left_swing_start = None

        # RIGHT LEG: STANCE -> SWING
        if (
            self.previous_right == "STANCE"
            and right_state == "SWING"
        ):
            if self.right_stance_start is not None:
                self.right_stance_duration = (
                    timestamp - self.right_stance_start
                )

            self.right_swing_start = timestamp

        # RIGHT LEG: SWING -> STANCE
        elif (
            self.previous_right == "SWING"
            and right_state == "STANCE"
        ):
            if self.right_swing_start is not None:
                self.right_swing_duration = (
                    timestamp - self.right_swing_start
                )

            if self.right_stance_start is not None:
                self.right_stride_duration = (
                    timestamp - self.right_stance_start
                )

            self.right_stance_start = timestamp
            self.right_swing_start = None

        self.previous_time = timestamp
        self.previous_left = left_state
        self.previous_right = right_state

        return self.snapshot()
