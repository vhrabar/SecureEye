import syslog
import time

import numpy as np

from i18n import _

# Import the root rubberstamp class
from rubberstamps import RubberStamp

#: Landmarks a detector must name for nod to track a face without dlib.
_REQUIRED_LANDMARKS = ("right_eye", "left_eye", "nose_tip")


class NodTracker:
    """
    Turns per-frame eye distance and nose position into a nod (yes) or a shake (no).

    Nose movement between two frames is measured as a percentage of the
    distance between the eyes, so it does not depend on how far the face is
    from the camera.
    """

    def __init__(self, min_distance, min_directions):
        """
        :param min_distance: smallest movement, in percent of the eye distance,
            that counts as a nod in one direction
        :param min_directions: direction changes needed on one axis to decide
        """
        self.min_distance = min_distance
        self.min_directions = min_directions
        self._last_eye_distance = None
        self._last_nose = None
        # Directions of recorded movements per axis, True for negative
        self._recorded = {"x": [], "y": []}

    def update(self, eye_distance, nose_x, nose_y):
        """
        Feed one frame.

        :return: True after a nod, False after a shake, None while undecided
        """
        nose = {"x": nose_x, "y": nose_y}
        if self._last_nose is None:
            self._last_nose = dict(nose)
            self._last_eye_distance = eye_distance

        # Average with the last frame to smooth out the eye distance
        avg_eye_distance = (self._last_eye_distance + eye_distance) / 2

        # Horizontal movement is shaking the head, vertical movement is nodding
        for axis in ("x", "y"):
            movement = (nose[axis] - self._last_nose[axis]) * 100 / max(avg_eye_distance, 1)
            recorded = self._recorded[axis]

            if abs(movement) > self.min_distance:
                # Only record a movement that changes direction
                if not recorded or recorded[-1] != (movement < 0):
                    recorded.append(movement < 0)

            if len(recorded) >= self.min_directions:
                return axis == "y"

            self._last_nose[axis] = nose[axis]

        self._last_eye_distance = eye_distance
        return None


def dlib_source(face_detector, pose_predictor):
    """
    Read the eyes and nose with dlib's 5-point shape predictor.

    Points 0 and 2 are the outer corners of the eyes, point 4 the nose.
    """

    def sample(frame):
        face_locations = face_detector(frame, 1)
        if len(face_locations) != 1:
            return None
        shape = pose_predictor(frame, face_locations[0])
        nose = shape.part(4)
        return shape.part(0).x - shape.part(2).x, nose.x, nose.y

    return sample


def landmark_source(detector):
    """
    Read the eyes and nose from a detector's own landmarks, such as YuNet's.

    :return: a sampler, or None if the detector does not name the eyes and nose
    """
    names = tuple(getattr(detector, "landmark_names", ()))
    if not all(name in names for name in _REQUIRED_LANDMARKS):
        return None
    right_eye, left_eye, nose = (names.index(name) for name in _REQUIRED_LANDMARKS)

    def sample(frame):
        faces = detector.detect(frame)
        if len(faces) != 1 or faces[0].landmarks.shape[0] != len(names):
            return None
        points = faces[0].landmarks
        eye_distance = float(np.linalg.norm(points[left_eye] - points[right_eye]))
        return eye_distance, float(points[nose][0]), float(points[nose][1])

    return sample


class nod(RubberStamp):
    def declare_config(self):
        """Set the default values for the optional arguments"""
        self.options["min_distance"] = 6
        self.options["min_directions"] = 2

    def source(self):
        """
        Pick how to read the eyes and nose on the active pipeline: dlib's shape
        predictor if it is loaded, otherwise the detector's own landmarks.

        :return: a sampler, or None if neither can track a face
        """
        if (
            getattr(self, "face_detector", None) is not None
            and getattr(self, "pose_predictor", None) is not None
        ):
            return dlib_source(self.face_detector, self.pose_predictor)
        detector = getattr(self, "detector", None)
        if detector is not None:
            return landmark_source(detector)
        return None

    def run(self):
        """Track a users nose to see if they nod yes or no"""
        sample = self.source()
        if sample is None:
            # Never pass silently: say why, then fail as the rule asks
            print(_("Nod rubberstamp cannot run: no eye and nose landmarks on this pipeline"))
            syslog.syslog(syslog.LOG_WARNING, "secureEye: nod rubberstamp cannot run: no landmarks")
            return not self.options["failsafe"]

        self.set_ui_text(_("Nod to confirm"), self.UI_TEXT)
        self.set_ui_text(_("Shake your head to abort"), self.UI_SUBTEXT)

        tracker = NodTracker(self.options["min_distance"], self.options["min_directions"])
        starttime = time.time()

        # Keep running the loop while we have not hit timeout yet
        while time.time() < starttime + self.options["timeout"]:
            # Read a frame from the camera
            ret, frame = self.video_capture.read_frame()

            # Apply CLAHE to get a better picture
            frame = self.clahe.apply(frame)

            # Only continue if exactly 1 face is visible in the frame
            points = sample(frame)
            if points is None:
                continue

            decision = tracker.update(*points)
            if decision is None:
                continue

            # Show confirmation for nodding yes, an abort message for shaking no
            if decision:
                self.set_ui_text(_("Confirmed authentication"), self.UI_TEXT)
            else:
                self.set_ui_text(_("Aborted authentication"), self.UI_TEXT)

            # Remove subtext
            self.set_ui_text("", self.UI_SUBTEXT)

            time.sleep(0.8)
            return decision

        # We've fallen out of the loop, so timeout has been hit
        return not self.options["failsafe"]
