"""
******************************************************************************
 file:      tools/blender_demos.py
 brief:     Erzeugt die 3D-Demos der Uebungen (demos/<uebung>.mp4) mit Blender: eine Trainerin
            (Mixamo-Figur mit ihren eigenen Materialien) sitzt halb aufgerichtet in einem Krankenbett,
            die Beine unter der Decke, und macht jede Uebung ein paar Mal vor, wie die Patienten
            in den Testvideos. Die App zeigt das Video waehrend der Einfuehrung (uebungslauf.py).
 author(s): Yahia Bannour
 date:      10.10.2026
 software:  Blender (Version: 5.2), laeuft in Blenders eigenem Python, nicht im venv
 ext. libs: Figur von Mixamo (Adobe, frei nutzbar, die Datei selbst darf nicht weitergegeben werden)
            Bett: "Simple Hospital Bed" von Yvo Pors (https://sketchfab.com/yvopors14), CC BY 4.0
            (https://creativecommons.org/licenses/by/4.0/), siehe BED_MODEL
            Texturen und HDRI: Poly Haven und ambientCG, CC0
 info:      Aufruf aus python/ (oder von ueberall):
              blender -b -P tools/blender_demos.py                  alle Uebungen
              blender -b -P tools/blender_demos.py -- butterfly     nur diese
              blender -b -P tools/blender_demos.py -- --version bett_v2   unter diesem Namen
              blender -b -P tools/blender_demos.py -- abduktion --stills   nur 3 Bilder (PNG) je Uebung
            Rendert mit Cycles, auf der GPU wenn vorhanden (OptiX oder CUDA), sonst auf der CPU.
            Schreibt demos/<uebung>.mp4 (1200x900, 30 fps, H.264) und demos/demos.blend (zum
            Nachbearbeiten, git-ignored), dazu eine Kopie jedes Videos und dieses Skripts unter
            demos/versions/<Version>/ (git-ignored), um Fassungen zu vergleichen.
            Dateien unter demos/assets/ (Texturen und HDRI laedt das Skript selbst):
              mixamo/Ch37_nonPBR.fbx     Figur, noetig (CHARACTER). Von mixamo.com: Charakter "Ch37",
                                         FBX Binary, With Skin, T-Pose
              mixamo/Sitting Idle.fbx    Atmen (IDLE), ohne die Datei bleibt es weg. Von mixamo.com:
                                         "Sitting Idle - Sitting With Breathing Idle", FBX Binary,
                                         Without Skin, 30 fps, ohne Keyframe-Reduktion
              motion/abduktion.jsonl     Zeitverlauf der Abduktion (MOTION_DIR), ohne die Datei gilt
                                         die feste Zeitleiste aus EXERCISES
              sketchfab/hospital_bed/    Bett als glTF (BED_MODEL), ohne die Datei ein einfaches Gestell
            In einem laufenden Blender nur aufbauen, ohne zu rendern:
              ns = runpy.run_path("tools/blender_demos.py", run_name="blender_demos")
              scene = ns["build_scene"](); ns["animate"](scene, "abduktion")
            Alles liegt in einer eigenen Szene (SCENE), andere Szenen bleiben unberuehrt.
            Die Figur schaut zur Kamera (-y), ihre linke Seite ist +x. Gerendert wird wie eine
            normale Kamera; die App spiegelt das Video wie das Kamerabild.
            Bewegungen: EXERCISES, Winkel in Grad, relativ zum Elternteil, bezogen auf eine Haltung
            mit am Rumpf entlang haengenden Armen und Beinen (der Rumpf lehnt im Bett nach hinten,
            seated()). Schulter/Huefte (Euler XYZ): x < 0 nach vorne,
            y < 0 seitlich nach aussen (links; rechts wird gespiegelt), z > 0 nach aussen drehen.
            Ellbogen/Handgelenk (Euler ZYX: erst verdrehen, dann beugen): x < 0 beugen, z < 0 die
            Handflaeche nach hinten drehen. Kopf (neck): z > 0 nach links. twist (nur z): dreht den
            Oberarm um die eigene Achse, bevor die Schulter ihn hebt (z < 0 nach innen); der Unterarm
            dreht mit, sein z gleicht das wieder aus. Aendert keinen Winkel des Zaehlers, aber die
            Haut: je weiter der Oberarm insgesamt von der T-Pose weg gedreht ist, desto mehr loest
            sich die Schulter optisch vom Rumpf (Flexion ohne twist: 177 Grad, Abduktion: 103 Grad).
            Die Gelenke sind unsichtbare Empties (JOINTS); jeder Knochen des Mixamo-Skeletts kopiert
            die Drehung seines Gelenks (BONES, Copy-Rotation-Constraints), so bleiben die Winkel
            unabhaengig vom Skelett. Die Schluesselbeine folgen dem Arm (girdle()), sonst drueckt
            ein gehobener Arm die Schulter in den Ruecken.
            Die Kamera steht am Fussende und stellt sich pro Uebung so weit weg, dass die Figur mit
            Haenden und Props in jedem Frame im Bild ist, ZOOM des Wegs zwischen ganzem Bett und
            Oberkoerper, die Figur waagrecht in der Mitte (fit_camera(), center()).
            Die Figur traegt ein Krankenhaushemd (gown()) statt ihrer Jacke; alle Bewegungen laufen um
            TEMPO langsamer als in EXERCISES bzw. in der Aufnahme.
******************************************************************************
"""
import datetime
import json
import math
import os
import shutil
import sys
import time
import urllib.request

import bmesh
import bpy
from mathutils import Euler, Matrix, Quaternion, Vector
from bpy_extras.object_utils import world_to_camera_view
from mathutils.bvhtree import BVHTree

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEMO_DIR = os.path.join(APP_DIR, "demos")
CHARACTER = os.path.join(DEMO_DIR, "assets", "mixamo", "Ch37_nonPBR.fbx")
# Mixamo-Clip "Sitting Idle" (Sitzen mit Atmen): ein Atemzug in 4.3 s, Brust und Schultern heben sich um
# 1-3 Grad, der Kopf gleicht 0.8 Grad aus. Er liegt in seiner eigenen Staerke ueber jeder Uebung
# (idle(), breathe()) und ist ausser der Uebung die einzige Bewegung; ohne die Datei bleibt sie weg.
IDLE = os.path.join(DEMO_DIR, "assets", "mixamo", "Sitting Idle.fbx")
IDLE_BONES = ("Spine", "Spine1", "Spine2", "Neck", "Head", "LeftShoulder", "RightShoulder")
IDLE_FADE = 0.6             # s: am Anfang und Ende eingeblendet, damit das Video nahtlos wiederholt
# Bewegung einer echten Patientin aus den Testvideos, relativ zu APP_DIR (siehe recorded())
MOTION_DIR = os.path.join("demos", "assets", "motion")

# Texturen und Licht von Poly Haven und ambientCG (beide CC0, frei), vom Skript selbst geladen und unter
# POLYHAVEN/AMBIENTCG abgelegt (git-ignored). Ohne Internet bleiben die Flaechen einfarbig.
# Pro Material: Quelle, Asset, Aufloesung, Kantenlaenge einer Kachel (m), Staerke der Struktur in der
# Farbe, Sheen (weicher Glanz von Stoff an den Kanten)
POLYHAVEN = os.path.join(DEMO_DIR, "assets", "polyhaven")
AMBIENTCG = os.path.join(DEMO_DIR, "assets", "ambientcg")
TEXTURED = {
    "blanket": ("polyhaven", "polar_fleece", "2k", 0.27, 0.35, 0.3),
    "sheet": ("polyhaven", "rough_linen", "2k", 0.27, 0.15, 0.25),
    "pillow": ("polyhaven", "rough_linen", "2k", 0.27, 0.2, 0.25),
    "backrest": ("polyhaven", "rough_linen", "2k", 0.27, 0.2, 0.25),
    "curtain": ("polyhaven", "rough_linen", "1k", 0.27, 0.2, 0.25),
    "wall": ("polyhaven", "beige_wall_001", "1k", 2.0, 0.25, 0.0),
    "panel": ("polyhaven", "silver_oak_veneer_02", "2k", 1.0, 0.45, 0.0),    # Holzpaneel wie im Zimmer der Testvideos, dunkelgruen
    "board": ("ambientcg", "Plastic010", "1K", 1.0, 0.1, 0.0),
}
HDRI = ("hospital_room_2", 0.15)         # Licht von allen Seiten wie in einem Krankenzimmer, Staerke
# Flaechenlichter mit Grund (Builder.lights()): weiches Tageslicht wie aus einem Fenster von ihrer linken
# Seite vorne (key), schwaecher warm von rechts (fill), von hinten oben, damit Haar und Schultern sich von
# der gruenen Wand loesen (rim). Name: Ort (m), Watt, Groesse (m, x y), Farbe; alle zielen auf LIGHT_TARGET
LIGHTS = {
    "key": ((2.4, -1.6, 2.4), 550, (2.0, 1.4), (0.93, 0.96, 1.0)),
    "fill": ((-2.2, -1.8, 2.2), 60, (2.5, 2.5), (1.0, 0.9, 0.8)),
    "rim": ((-0.8, 1.6, 2.6), 200, (1.0, 1.0), (1.0, 0.97, 0.92)),
}
LIGHT_TARGET = (0, 0, 1.0)
# Cycles (Pfadverfolgung) statt EEVEE: echtes Licht von Wand, Bett und Decke, weiche Kontaktschatten. Samples
# hoechstens, adaptiv bis zum Rauschwert; Lichtwege; Clamp gegen Gluehwuermchen auf Haut und Metall
CYCLES = {"samples": 32, "noise": 0.05, "bounces": 6, "clamp": 10.0}     # 128 Samples sehen gleich aus
# Haut: etwas Licht unter der Oberflaeche (Subsurface, Radius in m) statt Plastik, weniger matt als MATTE
SKIN = {"Subsurface Weight": 0.15, "Subsurface Scale": 0.01, "Roughness": 0.5}
FSTOP = 5.6                 # Tiefenschaerfe: Figur samt Haenden scharf, Wand und Infusionsstaender weich
# Farbe: AgX-Look, Belichtung, Vignette (Staerke am Rand, 0 = keine)
GRADE = {"look": "Medium High Contrast", "exposure": -0.2, "vignette": 0.3}

# Jeder Lauf legt seine Videos zusaetzlich unter VERSIONS/<Version>/ ab, mit einer Kopie dieses Skripts,
# damit sich die Fassungen spaeter vergleichen lassen (git-ignored, siehe main())
VERSIONS = os.path.join(DEMO_DIR, "versions")

SCENE = "DigiMob_Demo"
FPS = 30
PREVIEW = {"percent": 50, "samples": 4}    # --preview: 600x450, siehe preview_render()
RESOLUTION = (1200, 900)    # so gross zeigt die App das Bild (uebungslauf.DEMO_SIZE), 4:3 wie die Kamera
PREFIX = "Demo_"            # Namen aller Objekte der Szene
# Krankenbett (Meter): Oberkante der Matratze, ihre Dicke, Breite, Fussende (y), Laenge der
# Rueckenlehne; wie tief die Figur einsinkt
BED = {"top": 0.665, "thick": 0.19, "width": 0.9, "foot": -1.2, "back": 0.9, "sink": 0.02}
# Gestell, Kopf- und Fussteil, Seitengitter und Rollen: "Simple Hospital Bed" von Yvo Pors
# (https://sketchfab.com/3d-models/simple-hospital-bed-60651eac7e96454c8cf5c43a91412336, CC BY 4.0,
# siehe bed_model()). Ohne die Datei baut bed() ein einfaches Gestell aus Formen.
# Das Modell hat nur ein weisses Material; Teil -> Material (Object_3 ist seine flache Matratze, die
# wegfaellt, und in Object_9 steckt sein Kissen); in Metern ist es SCALE so gross wie importiert,
# BED (Breite, Hoehe der Matratze) passt dazu
BED_MODEL = os.path.join(DEMO_DIR, "assets", "sketchfab", "hospital_bed", "scene.gltf")
BED_MODEL_PARTS = {"Object_2": "metal", "Object_4": "plate", "Object_5": "board", "Object_6": "frame",
                   "Object_7": "metal", "Object_8": "frame", "Object_9": "frame", "Object_10": "plate",
                   "Object_11": "frame", "Object_12": "frame"}
BED_MODEL_SCALE = 0.007
MATTE = {"Metallic": 0.0, "Specular IOR Level": 0.3, "Roughness": 0.7}     # siehe matte()
# Die Figur in der Mitte etwas fuelliger (fuller()): um diesen Anteil waechst ihr Abstand zur Koerperachse
FULLER = {"belly": 0.32, "waist": 0.18, "back": 0.10}

# Gelenk -> Knochen des Mixamo-Skeletts (ohne das Praefix "mixamorig<n>:"), die seine Drehung uebernehmen
BONES = {"root": ["Hips"], "torso": ["Spine", "Spine1", "Spine2"], "neck": ["Neck", "Head"]}
for _s, _n in (("L", "Left"), ("R", "Right")):
    BONES.update({f"clavicle_{_s}": [f"{_n}Shoulder"], f"twist_{_s}": [f"{_n}Arm"],
                  f"elbow_{_s}": [f"{_n}ForeArm"], f"wrist_{_s}": [f"{_n}Hand"],
                  f"hip_{_s}": [f"{_n}UpLeg"], f"knee_{_s}": [f"{_n}Leg"], f"ankle_{_s}": [f"{_n}Foot"]})
# Die Figur steht in der T-Pose; diese Knochen werden fuer die Winkel 0 senkrecht nach unten gedreht
HANGING = {f"{n}{b}" for n in ("Left", "Right") for b in ("Arm", "ForeArm", "Hand", "UpLeg", "Leg")}
FINGERS = ("Index", "Middle", "Ring", "Pinky", "Thumb")
# Lockere Hand (Grad je Glied 1-3): zum kleinen Finger hin staerker gebeugt, wie eine entspannte Hand;
# auf dem Weg nach oben (motion) streckt sie sich um FINGER_OPEN davon
FINGER_CURL = {"Index": (10, 14, 10), "Middle": (14, 18, 12), "Ring": (18, 22, 14), "Pinky": (22, 26, 16),
               "Thumb": (0, 10, 10)}
FINGER_OPEN = 0.6

# Im Bett: Oberkoerper und Rueckenlehne recline Grad aus der Senkrechten nach hinten, Knie (Grad
# gebeugt), Fuesse (x > 0 die Zehen nach vorne), der Kopf gleicht diesen Anteil der Neigung aus
# und schaut zur Kamera
SEAT = {"recline": 35, "knee": 10, "ankle": 0, "head": 0.6}

# Gelenk -> Elterngelenk (root ist die Figur)
JOINTS = {"torso": "root", "neck": "torso", "hip_L": "root", "hip_R": "root"}
for _s in "LR":
    JOINTS.update({f"clavicle_{_s}": "torso", f"shoulder_{_s}": "torso", f"twist_{_s}": f"shoulder_{_s}",
                   f"elbow_{_s}": f"twist_{_s}",
                   f"wrist_{_s}": f"elbow_{_s}", f"knee_{_s}": f"hip_{_s}", f"ankle_{_s}": f"knee_{_s}"})
TWIST_FIRST = ("elbow", "wrist", "neck")   # Euler ZYX: erst um die eigene Achse drehen, dann beugen
# Schluesselbein zum Arm, siehe girdle(). Ueber dem Kopf (Abduktion) hebt es sich bis top: mit
# weniger (28 Grad) biegt der Oberarm so weit gegen die Schulter ab, dass die Jacke an Schulter und Achsel eine
# Kante wirft, mehr zieht die Schultern zu den Ohren hoch. Mit haengenden Armen steht es rest Grad hoeher als in
# der T-Pose, sonst haengen die Schultern schraeg nach unten (Rotation, Halswirbelsaeule)
GIRDLE = {"start": 35, "ratio": 0.3, "top": 36, "reach": 15, "rest": 12}

# Corrective Smooth an Schultern und Oberarmen (Gewichte dieser Knochen, character()): mit den Armen ueber
# dem Kopf knickt die Jacke sonst an der Schulter. Auf der ganzen Figur wuerde die Glaettung den Hals durch
# den Kragen druecken, deshalb nur hier. Dazu jede Achsel im Umkreis armpit (m, um ARMPIT["below"] unter dem
# Schultergelenk, zum Rand weich), sonst knittert die Jacke dort mit dem Arm ueber dem Kopf.
# Die Figur hat Dual-Quaternion-Skinning (Preserve Volume, character()): mit linearer Haut (Linear Blend
# Skinning) verliert ein Gelenk weit von der T-Pose Volumen, die Schulter faellt ein und knickt. Damit
# genuegen 30 Iterationen: viel mehr lassen die Schultern schmal wirken, ohne Glaettung bleiben in der
# Achsel Beulen
SHOULDER_SMOOTH = {"bones": ("LeftArm", "RightArm", "LeftShoulder", "RightShoulder"), "iterations": 30,
                   "factor": 1.0, "armpit": 0.18}

# Achseln der Jacke (armpit_weights()). Mit dem Arm ueber dem Kopf (Flexion, Abduktion) dreht sich der Oberarm
# 90 Grad weg von der T-Pose, in der die Haut gebunden ist. Die Falten vorne und hinten an der Achsel haengen
# in der Figur zu gleichen Teilen an Schluesselbein, Oberarm und Brust, und das auf wenigen Zentimetern: dort
# zieht sich die ganze Drehung zusammen, die Dreiecke werden bis 3,2fach gedehnt und die Punkte des Hemds
# verschmieren. Mit geglaetteten Gewichten verteilt sich die Dehnung. Gemessen (Flaeche je Dreieck gegen die
# T-Pose, 15 cm um die Achsel): ueber 2fach gedehnt sind bei der Abduktion noch 5 statt 51 Dreiecke, bei der
# Flexion noch 14 statt 49.
# below: Achsel so tief unter dem Schultergelenk (m, fuer SHOULDER_SMOOTH); center: Mitte der Glaettung so
# tief; radius: bis dahin weich ausgeblendet; neck: Abstand zum Hals (m), ab dem geglaettet wird (ohne ihn
# rutschte der Kragen vom Hals); iterations, factor: Glaettung der Gewichte
ARMPIT = {"below": 0.08, "center": 0.06, "radius": 0.28, "neck": (0.10, 0.16), "iterations": 200, "factor": 0.5}

# Krankenhaushemd statt der Jacke der Figur (gown()): weiss mit kleinen dunkelblauen Punkten im
# Raster wie das Hemd der Pflegekraft in den Aufnahmen. Farben linear RGB, Abstand und Durchmesser der
# Punkte in Metern auf dem Stoff
GOWN = {"color": (0.78, 0.80, 0.83), "dots": (0.02, 0.04, 0.14), "spacing": 0.022, "dot": 0.007,
        "roughness": 0.8, "sheen": 0.3}

# Flache Farben (linear RGB) fuer Krankenzimmer und Props, wie im Zimmer der Testvideos,
# nur die Wandverkleidung hinter dem Bett dunkelgruen statt Holz. Kissen und Lehne dunkelblau wie die
# Decke: Kopf, Haende und das weisse Hemd heben sich davon fuer aeltere Augen deutlich ab
COLORS = {
    "floor": (0.38, 0.37, 0.35),
    "wall": (0.55, 0.57, 0.58),
    "panel": (0.012, 0.05, 0.024),
    "white": (0.80, 0.80, 0.78),
    "sheet": (0.78, 0.80, 0.82),
    "pillow": (0.04, 0.16, 0.50),
    "backrest": (0.04, 0.16, 0.50),
    "blanket": (0.04, 0.16, 0.50),
    "curtain": (0.36, 0.55, 0.52),
    "drip": (0.85, 0.88, 0.9),
    "frame": (0.55, 0.56, 0.58),
    "board": (0.70, 0.69, 0.66),
    "rail": (0.72, 0.72, 0.70),
    "socket": (0.06, 0.06, 0.07),
    "switch": (0.05, 0.35, 0.10),
    "cable_red": (0.60, 0.03, 0.02),
    "sky": (0.55, 0.80, 1.00),
    "wood": (0.70, 0.45, 0.22),
    "metal": (0.45, 0.46, 0.50),
    "plate": (0.08, 0.08, 0.10),
}

# Kamera je Uebung: Drehung um die Figur (Grad, > 0 von ihrer linken Seite), Neigung nach unten (Grad).
# Den Abstand bestimmt fit_camera().
VIEWS = {
    "full": (0, 22),
    "oblique": (35, 22),
}
MARGIN = 0.04               # Rand um Figur und Bett, Anteil der Bildhoehe
# Die Kamera geht diesen Anteil des Wegs vom ganzen Bett (0) zur Figur allein (1, ohne die Beine unter
# der Decke, UNDER_BLANKET); das Fussende darf dabei aus dem Bild gehen, die Figur nie
ZOOM = 0.8
# Alle Bewegungen so viel langsamer als in EXERCISES bzw. in der Aufnahme (motion); Atmen und
# Ausblenden bleiben in Echtzeit
TEMPO = 1.4
UNDER_BLANKET = ("Pants", "Sneakers")   # Meshes der Figur, die die Decke verdeckt


# ---------- Posen ----------

def side(s, **joints):
    """Gelenkwinkel einer Seite ("L" oder "R"), fuer die linke Seite angegeben: rechts wird y und z
    gespiegelt, damit dieselben Zahlen dieselbe Bewegung auf beiden Seiten sind."""
    return {f"{j}_{s}": rot if s == "L" else mirror(rot) for j, rot in joints.items()}


def both(**joints):
    return {**side("L", **joints), **side("R", **joints)}


def mirror(rot):
    return (rot[0], -rot[1], -rot[2])


def seated(recline, turn=0):
    """Sitzen im Bett: Becken und Ruecken lehnen recline Grad nach hinten (root, x < 0), die Beine
    liegen flach auf der Matratze, die Knie leicht gebeugt. Der Kopf nickt einen Teil davon wieder
    nach vorne; turn dreht ihn danach um seine eigene Achse (> 0 nach links)."""
    knee = SEAT["knee"]
    return {"root": (-recline, 0, 0), "neck": (SEAT["head"] * recline, 0, turn),
            **both(hip=(recline - 90 - knee / 2, -3, 0), knee=(knee, 0, 0), ankle=(SEAT["ankle"], 3, 0))}


# Grundhaltung: halb sitzend an der Rueckenlehne, die Oberarme haengen am Rumpf entlang, die Haende liegen
# neben der Huefte auf dem Bett (unterste Stelle der Hand knapp 2 cm ueber dem Laken)
REST = {
    "torso": (0, 0, 0),
    **both(shoulder=(3, -14, 0), twist=(0, 0, 0), elbow=(-12, 0, 0), wrist=(0, 0, 0)),
    **seated(SEAT["recline"]),
}


def arm_direction(shoulder):
    """Richtung des Oberarms (linke Seite) bei diesen Schulterwinkeln, 0 = haengend."""
    return Euler([math.radians(a) for a in shoulder], "XYZ").to_matrix() @ Vector((0, 0, -1))


def elevation(shoulder):
    """Wie weit der Oberarm (linke Seite) gehoben ist, in Grad: 0 haengend, 180 senkrecht nach oben."""
    return math.degrees(math.acos(max(-1.0, min(1.0, -arm_direction(shoulder).z))))


def girdle(shoulder, start, ratio, top, reach, rest):
    """Schluesselbein zur Schulter (linke Seite): rest Grad gehoben, hebt sich weiter, wenn der Arm ueber
    start Grad steigt (ratio davon, hoechstens top Grad), und schiebt die Schulter nach vorne/hinten, wenn
    der Arm dorthin zeigt."""
    arm = arm_direction(shoulder)
    forward = -arm.y * math.sqrt(max(0.0, 1 - arm.z * arm.z))
    return (0, -max(rest, min(top, ratio * max(0, elevation(shoulder) - start))), -reach * forward)


def full_pose(pose):
    """REST + pose mit den Schluesselbeinen zu den Schultern."""
    pose = {**REST, **pose}
    pose["clavicle_L"] = girdle(pose["shoulder_L"], **GIRDLE)
    pose["clavicle_R"] = mirror(girdle(mirror(pose["shoulder_R"]), **GIRDLE))
    return pose


def timeline(peaks, move=1.0, hold=0.4, rest=0.4, via_rest=True, via=None):
    """[(t, pose)]: aus der Grundhaltung ({}) zu jeder Pose in peaks, dort halten, und (via_rest)
    zurueck. Beginnt und endet in der Grundhaltung, damit das Video nahtlos wiederholt. via: Pose auf
    halbem Weg hin und zurueck (nur mit via_rest)."""
    t = rest
    keys = [(0.0, {}), (t, {})]
    for peak in peaks:
        if via:
            keys.append((t + move / 2, via))
        t += move
        keys.append((t, peak))
        t += hold
        keys.append((t, peak))
        if via_rest:
            if via:
                keys.append((t + move / 2, via))
            t += move
            keys.append((t, {}))
            t += rest
            keys.append((t, {}))
    if not via_rest:
        t += move
        keys.append((t, {}))
        t += rest
        keys.append((t, {}))
    return keys


# Arm um 90 Grad nach aussen gedreht (Oberarm 22.5, Unterarm 45, Hand 22.5): ueber dem Kopf zeigen die
# Handflaechen dann nach vorne zur Kamera. Jede
# 90 Grad drehen die Handflaeche des gehobenen Arms um eine Vierteldrehung: 0 nach aussen, 90 nach
# vorne, 180 zueinander
PALMS_FORWARD = dict(twist=(0, 0, 22.5), elbow=(-5, 0, 45), wrist=(0, 0, 22.5))
# die halbe Drehung, auf halbem Weg nach oben
HALF_TURN = {joint: (rot[0], rot[1], rot[2] / 2) for joint, rot in PALMS_FORWARD.items()}

# Stab im Obergriff: Unterarm und Hand drehen die Handflaeche nach hinten
OVERHAND = dict(elbow=(-10, 0, -50), wrist=(0, 0, -40))

# Pro Uebung: base = Grundhaltung dieser Uebung (ueber REST), keys = Zeitleiste oder motion = Verlauf
# aus einer Aufnahme (siehe recorded()), props, Kamera, fist = Faust (mit Hanteln/Stab). Die Ausschlaege
# gehen deutlich ueber die Schwellen der Zaehler hinaus.
# Das Tempo (move/hold/rest von timeline()) folgt den Aufnahmen: eine Wiederholung pro Seite dauert
# so lange wie dort im Median (Abstand der Zaehlschritte, recordings/<uebung>/*/keypoints_full.jsonl).
# motion: rec = Keypoints-Datei (relativ zu APP_DIR), reps = so viele Wiederholungen, signal = Winkel, der den Fortschritt misst (SIGNALS), path =
# [(Fortschritt, Pose)] bis zur Spitze bei 1.0 (0 ist die Grundhaltung). Jeder Arm folgt seinem eigenen
# Verlauf in der Aufnahme, jede Wiederholung erreicht genau die Pose bei 1.0.
EXERCISES = {
    # Arme seitlich bis ueber den Kopf, 15 Grad nach vorne in der Ebene des Schulterblatts, oben 170 Grad, die
    # Arme ein leichtes V (Zaehler: > 150 Grad; Aufnahmen 2.9 s). Weiter nach innen knittert die Jacke unten in
    # der Achsel, so weit kann sich die Haut der Figur nicht beugen
    # Auf dem ganzen Weg nach oben dreht der Arm gleichmaessig nach aussen: in Schulterhoehe die halbe
    # Drehung, ueber dem Kopf zeigen die Handflaechen zur Kamera. Die Drehung teilen sich Oberarm (twist),
    # Unterarm und Hand, sonst verdreht die Haut an der Schulter (siehe twist im Kopf)
    # Zeitverlauf aus dem Testvideo (motion: die ersten 3 ihrer 5 Wiederholungen)
    "abduktion": {
        "keys": timeline([both(shoulder=(-15, -170, 0), **PALMS_FORWARD)] * 3,
                         via=both(shoulder=(-7.5, -92, 0), **HALF_TURN)),
        "motion": {"rec": os.path.join(MOTION_DIR, "abduktion.jsonl"), "signal": "shoulder", "reps": 3,
                   "path": [(0.5, both(shoulder=(-7.5, -92, 0), **HALF_TURN)),
                            (1.0, both(shoulder=(-15, -170, 0), **PALMS_FORWARD))]},
    },
    # Arme seitlich bis 90 Grad (Zaehler: > 70 Grad); Aufnahmen 2.5 s
    "seitenheben": {
        "keys": timeline([both(shoulder=(0, -92, 0), elbow=(-3, 0, 0))] * 3, move=0.85),
    },
    # Stab schulterbreit auf den Oberschenkeln, gestreckt nach vorne bis ueber den Kopf (Zaehler: > 140 Grad;
    # Aufnahmen 2.6 s)
    "flexion_schulter": {
        "base": both(shoulder=(-40, 0, 0), **OVERHAND),
        # Oben den Oberarm 40 Grad nach innen drehen, den Unterarm zurueck: der Griff bleibt gleich. Mit viel
        # mehr beult die Seite unter der Achsel aus, mit 0 knickt die Jacke innen in der Achsel (armpit_weights())
        "keys": timeline([both(shoulder=(-168, 0, 0), twist=(0, 0, -40), elbow=(-3, 0, -10), wrist=(0, 0, -40))] * 3,
                         move=0.9),
        "props": ["stick"],
        "fist": True,
    },
    # Ein Arm schwingt gestreckt nach vorne bis ueber den Kopf und zurueck aufs Bett, dann der andere; sie
    # bleibt an der Lehne, der andere Arm liegt still (wie die Pflegekraft in recordings/mobilisation_schulter/
    # rec5-6; Zaehler: > 70 Grad; Aufnahmen 2.2 s pro Arm)
    "mobilisation_schulter": {
        "keys": timeline([side("L", shoulder=(-150, -10, 0), elbow=(-10, 0, 0)),
                          side("R", shoulder=(-150, -10, 0), elbow=(-10, 0, 0))] * 2, move=0.8, hold=0.3, rest=0.3),
    },
    # Unterarme abwechselnd, dann beide zur Schulter (Zaehler: Ellbogen < 110 Grad; Aufnahmen 2.0 s)
    "bizepscurls": {
        "keys": timeline([side("L", elbow=(-140, 0, 0)), side("R", elbow=(-140, 0, 0))] * 2
                         + [both(elbow=(-140, 0, 0))], move=0.7, hold=0.3, rest=0.3),
        "props": ["dumbbells"],
        "fist": True,
    },
    # Oberarme knapp unter Schulterhoehe, Unterarme senkrecht: Ellbogen vorne zusammen -> zur Seite auf
    # (Aufnahmen 2.4 s)
    "butterfly": {
        "base": both(shoulder=(-72, 0, -18), elbow=(-108, 0, 0)),
        "keys": timeline([both(shoulder=(-72, 0, 85), elbow=(-108, 0, 0))] * 3, move=0.82),
        "props": ["dumbbells"],
        "fist": True,
    },
    # Oberarme am Koerper, Ellbogen 90 Grad: Unterarme nach aussen drehen (Aufnahmen 2.1 s)
    "rotation": {
        # die Oberarme 10 Grad vom Koerper: liegen sie an, wirken die Schultern schmal und haengend
        "base": both(shoulder=(0, -10, 0), elbow=(-90, 0, 0)),
        "keys": timeline([both(shoulder=(0, -10, 70), elbow=(-90, 0, 0))] * 3, move=0.65),
    },
    # Kopf nach links und direkt nach rechts drehen (Zaehler: > 35 Grad; Aufnahmen 3.1 s pro Seite)
    "halswirbelsaeule": {
        "keys": timeline([{"neck": seated(SEAT["recline"], 60)["neck"]},
                          {"neck": seated(SEAT["recline"], -60)["neck"]}] * 2, hold=0.5, via_rest=False),
    },
}


# ---------- Bewegung aus den Aufnahmen ----------

# Keypoints (MediaPipe Pose, 33 Punkte, Format der Aufnahmen) einer echten Patientin im Krankenbett, aus
# einem Testvideo, gespeichert unter MOTION_DIR,
# geben einer Uebung den Zeitverlauf eines Menschen: wie schnell jeder Arm hoch geht, wie lange er oben
# bleibt, wie weit er dem anderen nachlaeuft. Die Winkel der Arme kommen weiter aus EXERCISES, nur ihr
# Verlauf aus dem Video. Kopf und Rumpf nimmt die Demo nicht aus der Aufnahme: es bewegt sich nur, was die
# Uebung bewegt, dazu das Atmen (breathe()). Ohne die Datei: timeline() aus keys.
FRAME_SIZE = (4, 3)         # Seitenverhaeltnis des Kamerabilds, fuer Winkel im Bild
# Pro Signal und Seite der Winkel a-b-c bei b (MediaPipe-Nummern)
SIGNALS = {"shoulder": {"L": (23, 11, 13), "R": (24, 12, 14)}}     # Huefte-Schulter-Ellbogen wie der Zaehler
MOTION_SMOOTH = 0.07        # s: Gauss gegen das Zittern der Erkennung
MOTION_REST = 0.3           # s Ruhe vor der ersten und nach der letzten Wiederholung


def gauss(values, sigma):
    """Glaettet eine Liste mit einem Gauss von sigma Frames (an den Enden der Randwert)."""
    radius = max(1, round(3 * sigma))
    weights = [math.exp(-0.5 * (k / sigma) ** 2) for k in range(-radius, radius + 1)]
    n = len(values)
    return [sum(w * values[min(n - 1, max(0, i + k - radius))] for k, w in enumerate(weights)) / sum(weights)
            for i in range(n)]


def resample(times, values, start, count, rate):
    """values (zu times) linear auf das Raster der Demo, rate Werte pro Sekunde der Aufnahme ab start."""
    out, j = [], 0
    for k in range(count):
        t = start + k / rate
        while j < len(times) - 2 and times[j + 1] < t:
            j += 1
        u = min(1.0, max(0.0, (t - times[j]) / (times[j + 1] - times[j])))
        out.append(values[j] + u * (values[j + 1] - values[j]))
    return out


def recorded(rec, signal, reps=None):
    """Verlauf einer Aufnahme (rec: Keypoints-Datei relativ zu APP_DIR) im Takt der Demo, von kurz vor
    der ersten bis kurz nach der letzten (reps: nur den ersten so vielen) Wiederholung: progress[Seite]
    0 (Ruhe) .. 1 (Spitze jeder einzelnen Wiederholung), Seiten aus Sicht der Person, und start (s in der
    Aufnahme)."""
    times, points = [], []
    with open(os.path.join(APP_DIR, rec)) as f:
        for line in f:
            frame = json.loads(line)
            if frame["pose_landmarks"]:
                times.append(frame["timestamp"])
                points.append([(p[0] * FRAME_SIZE[0], p[1] * FRAME_SIZE[1]) for p in frame["pose_landmarks"]])
    # Ein Frame der Demo ist 1 / rate s der Aufnahme: um TEMPO langsamer
    rate = FPS * TEMPO
    count = int((times[-1] - times[0]) * rate)

    def series(fn, smooth):
        return gauss(resample(times, [fn(p) for p in points], times[0], count, rate), smooth * rate)

    def angle(p, a, b, c):
        u = (p[a][0] - p[b][0], p[a][1] - p[b][1])
        v = (p[c][0] - p[b][0], p[c][1] - p[b][1])
        return math.degrees(abs(math.atan2(u[0] * v[1] - u[1] * v[0], u[0] * v[0] + u[1] * v[1])))

    arms = {s: series(lambda p, s=s: angle(p, *SIGNALS[signal][s]), MOTION_SMOOTH) for s in "LR"}

    # Wiederholungen: ueber der Mitte zwischen Ruhe und Spitze; davor und danach das Minimum
    progress, bounds = {}, []
    for s, a in arms.items():
        ordered = sorted(a)
        mid = (ordered[len(a) // 10] + ordered[len(a) * 9 // 10]) / 2
        ups = [i for i in range(1, count) if a[i - 1] < mid <= a[i]]
        downs = [i for i in range(1, count) if a[i - 1] >= mid > a[i]]
        ups = [u for u in ups if any(d > u for d in downs)][:reps]
        downs = [next(d for d in downs if d > u) for u in ups]
        peaks = [max(range(u, d), key=a.__getitem__) for u, d in zip(ups, downs)]
        look = round(rate)
        lows = ([min(range(max(0, ups[0] - look), ups[0]), key=a.__getitem__)]
                + [min(range(d, u), key=a.__getitem__) for d, u in zip(downs, ups[1:])]
                + [min(range(downs[-1], min(count, downs[-1] + look)), key=a.__getitem__)])
        p = [0.0] * count
        for i, peak in enumerate(peaks):
            for lo, hi in ((lows[i], peak), (peak, lows[i + 1])):
                rest = a[lo if hi == peak else hi]
                for k in range(lo, hi + 1):
                    p[k] = max(0.0, min(1.0, (a[k] - rest) / (a[peak] - rest)))
        progress[s] = p
        bounds += [lows[0], lows[-1]]
    pad = round(MOTION_REST * rate)
    start, end = max(0, min(bounds) - pad), min(count - 1, max(bounds) + pad)
    return {"progress": {s: p[start:end + 1] for s, p in progress.items()},
            "start": times[0] + start / rate}   # s in der Aufnahme, zum Vergleich mit ihrem Video


def along(path, progress, s, base):
    """Gelenke der Seite s bei diesem Fortschritt: linear zwischen den Posen von path, ab der
    Grundhaltung (REST + base) bei 0."""
    points = [(0.0, {})] + path
    names = {j for _, pose in path for j in pose if j.endswith("_" + s)}
    for (p0, a), (p1, b) in zip(points, points[1:]):
        if progress <= p1 or p1 == points[-1][0]:
            u = (progress - p0) / (p1 - p0)
            a, b = {**REST, **base, **a}, {**REST, **base, **b}
            return {j: tuple(x + u * (y - x) for x, y in zip(a[j], b[j])) for j in names}


# ---------- Szene ----------

def material(name, color, roughness=0.7):
    mat = bpy.data.materials.new(PREFIX + name)
    bsdf = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    bsdf.inputs["Base Color"].default_value = (*color, 1.0)
    bsdf.inputs["Roughness"].default_value = roughness
    mat.diffuse_color = (*color, 1.0)
    return mat


def polyhaven(asset, kind, res="1k", fmt="jpg"):
    """Pfad einer Datei eines Poly-Haven-Assets (kind z.B. "Diffuse", "nor_gl", "Rough", "hdri"); laedt sie
    beim ersten Mal nach POLYHAVEN. None, wenn das nicht geht (kein Internet)."""
    path = os.path.join(POLYHAVEN, f"{asset}_{kind}_{res}.{fmt}")
    if os.path.exists(path):
        return path

    def get(url):
        return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "DigiMob-blender_demos"}),
                                      timeout=60)
    try:
        with get(f"https://api.polyhaven.com/files/{asset}") as response:
            url = json.load(response)[kind][res][fmt]["url"]
        os.makedirs(POLYHAVEN, exist_ok=True)
        with get(url) as response, open(path + ".part", "wb") as f:
            shutil.copyfileobj(response, f)
        os.replace(path + ".part", path)
        print(f"Poly Haven: {os.path.basename(path)} geladen")
        return path
    except Exception as e:
        print(f"Poly Haven: {asset} {kind} nicht geladen ({e}), die Flaeche bleibt ohne Textur")
        return None


def polyhaven_maps(asset, res):
    return {"color": polyhaven(asset, "Diffuse", res), "normal": polyhaven(asset, "nor_gl", res),
            "rough": polyhaven(asset, "Rough", res)}


def ambientcg_maps(asset, res):
    """Farbe, Normal- und Roughness-Map eines ambientCG-Materials; laedt das Zip beim ersten Mal nach
    AMBIENTCG und entpackt es. Ohne Internet leere Karten."""
    import zipfile
    folder = os.path.join(AMBIENTCG, f"{asset}_{res}")
    if not os.path.isdir(folder):
        try:
            url = f"https://ambientcg.com/get?file={asset}_{res}-JPG.zip"
            request = urllib.request.Request(url, headers={"User-Agent": "DigiMob-blender_demos"})
            os.makedirs(AMBIENTCG, exist_ok=True)
            with urllib.request.urlopen(request, timeout=60) as response, open(folder + ".zip", "wb") as f:
                shutil.copyfileobj(response, f)
            with zipfile.ZipFile(folder + ".zip") as z:
                z.extractall(folder)
            os.remove(folder + ".zip")
            print(f"ambientCG: {asset} geladen")
        except Exception as e:
            print(f"ambientCG: {asset} nicht geladen ({e}), die Flaeche bleibt ohne Textur")
            return {}
    files = os.listdir(folder)

    def find(suffix):
        name = next((n for n in files if n.endswith(suffix)), None)
        return os.path.join(folder, name) if name else None
    return {"color": find("_Color.jpg"), "normal": find("_NormalGL.jpg"), "rough": find("_Roughness.jpg")}


def textured(name, color, maps, size, detail, roughness=0.85, sheen=0.0):
    """Material in color mit der Struktur einer Textur (maps: color/normal/rough, Pfade oder None): ihre
    Helligkeit moduliert die Farbe um detail (relativ zu ihrem Mittel, die Farbe der Textur selbst faellt
    weg), dazu Normal- und Roughness-Map, und sheen fuer Stoff. Box-Projektion in Objektkoordinaten, die
    Formen haben keine UVs."""
    import numpy
    mat = material(name, color, roughness)
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    if sheen:
        bsdf.inputs["Sheen Weight"].default_value = sheen
        bsdf.inputs["Sheen Tint"].default_value = (1, 1, 1, 1)
    mapping = nt.nodes.new("ShaderNodeMapping")
    mapping.inputs["Scale"].default_value = [1 / size] * 3
    nt.links.new(nt.nodes.new("ShaderNodeTexCoord").outputs["Object"], mapping.inputs["Vector"])

    def image(kind):
        path = maps.get(kind)
        if not path:
            return None, None
        img = bpy.data.images.load(path, check_existing=True)
        if kind != "color":
            img.colorspace_settings.name = "Non-Color"
        node = nt.nodes.new("ShaderNodeTexImage")
        node.image, node.projection, node.projection_blend = img, "BOX", 0.3
        nt.links.new(mapping.outputs["Vector"], node.inputs["Vector"])
        return node, img

    def math_node(operation, a, b):
        node = nt.nodes.new("ShaderNodeMath")
        node.operation = operation
        for socket, value in zip(node.inputs, (a, b)):
            if isinstance(value, float):
                socket.default_value = value
            else:
                nt.links.new(value, socket)
        return node.outputs[0]

    diffuse, img = image("color")
    if diffuse:
        pixels = numpy.empty(len(img.pixels), dtype=numpy.float32)
        img.pixels.foreach_get(pixels)
        rgb = pixels.reshape(-1, 4)[:, :3]
        mean = float((rgb @ numpy.array([0.2126, 0.7152, 0.0722], dtype=numpy.float32)).mean())
        bw = nt.nodes.new("ShaderNodeRGBToBW")
        nt.links.new(diffuse.outputs["Color"], bw.inputs["Color"])
        # 1 + detail * (Helligkeit / Mittel - 1)
        factor = math_node("ADD", math_node("MULTIPLY", math_node("SUBTRACT", math_node("DIVIDE", bw.outputs[0], mean),
                                                                       1.0), detail), 1.0)
        tint = nt.nodes.new("ShaderNodeMix")
        tint.data_type, tint.blend_type = "RGBA", "MULTIPLY"
        tint.inputs["Factor"].default_value = 1.0
        tint.inputs["A"].default_value = (*color, 1.0)
        nt.links.new(factor, tint.inputs["B"])
        nt.links.new(tint.outputs["Result"], bsdf.inputs["Base Color"])
    normal, _ = image("normal")
    if normal:
        normal_map = nt.nodes.new("ShaderNodeNormalMap")
        nt.links.new(normal.outputs["Color"], normal_map.inputs["Color"])
        nt.links.new(normal_map.outputs["Normal"], bsdf.inputs["Normal"])
    rough, _ = image("rough")
    if rough:
        nt.links.new(rough.outputs["Color"], bsdf.inputs["Roughness"])
    return mat


def vinyl(name, color):
    """Krankenhausboden: Vinyl mit feinen hellen und dunklen Sprenkeln, leicht glaenzend."""
    mat = material(name, color, roughness=0.35)
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    coords = nt.nodes.new("ShaderNodeTexCoord")
    ramp_in = None
    for scale, light in ((90.0, 1.35), (140.0, 0.7)):
        voronoi = nt.nodes.new("ShaderNodeTexVoronoi")
        voronoi.inputs["Scale"].default_value = scale
        nt.links.new(coords.outputs["Object"], voronoi.inputs["Vector"])
        dots = nt.nodes.new("ShaderNodeMapRange")
        dots.inputs["From Min"].default_value, dots.inputs["From Max"].default_value = 0.08, 0.12
        dots.inputs["To Min"].default_value, dots.inputs["To Max"].default_value = 1.0, 0.0
        nt.links.new(voronoi.outputs["Distance"], dots.inputs["Value"])
        mix = nt.nodes.new("ShaderNodeMix")
        mix.data_type = "RGBA"
        nt.links.new(dots.outputs["Result"], mix.inputs["Factor"])
        if ramp_in:
            nt.links.new(ramp_in, mix.inputs["A"])
        else:
            mix.inputs["A"].default_value = (*color, 1.0)
        mix.inputs["B"].default_value = (*[c * light for c in color], 1.0)
        ramp_in = mix.outputs["Result"]
    # grossflaechig leicht fleckig, wie ein echter Boden
    noise = nt.nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = 0.8
    nt.links.new(coords.outputs["Object"], noise.inputs["Vector"])
    mottle = nt.nodes.new("ShaderNodeMapRange")
    mottle.inputs["To Min"].default_value, mottle.inputs["To Max"].default_value = 0.9, 1.1
    nt.links.new(noise.outputs["Fac"], mottle.inputs["Value"])
    shade = nt.nodes.new("ShaderNodeMix")
    shade.data_type, shade.blend_type = "RGBA", "MULTIPLY"
    shade.inputs["Factor"].default_value = 1.0
    nt.links.new(ramp_in, shade.inputs["A"])
    nt.links.new(mottle.outputs["Result"], shade.inputs["B"])
    nt.links.new(shade.outputs["Result"], bsdf.inputs["Base Color"])
    return mat


def matte(mat):
    """Die Materialien der Mixamo-Figur kommen aus dem FBX-Import halb metallisch, mit Specular- und
    Glanz-Map (als Roughness gelesen): Haut und Jacke glaenzen. MATTE ersetzt diese Werte."""
    bsdf = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    for name, value in MATTE.items():
        for link in [l for l in mat.node_tree.links if l.to_socket == bsdf.inputs[name]]:
            mat.node_tree.links.remove(link)
        bsdf.inputs[name].default_value = value


def gown(source, meshes):
    """Krankenhaushemd (GOWN) aus dem Material source der Figur, fuer Jacke und Hose (meshes): weiss mit
    dunkelblauen Punkten im Raster, glatt. Die Normal-Map der Jacke faellt weg: ihre eingebackenen Naehte
    und Falten unter der Achsel werden mit dem gehobenen Arm gedehnt und sehen dann zerkratzt aus.
    Die Punkte liegen in den UVs, haften also am Stoff, wie er sich auch bewegt. Jacke und Hose teilen sich
    mit der Haut einen Texturatlas mit etwa gleich dichten UVs: deren Massstab (Meter je UV-Einheit) gibt
    den Abstand der Punkte in Metern. Auf jedem Mesh muss das Material schon matt sein (matte())."""
    mat = source.copy()
    mat.name = PREFIX + "gown"
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    for link in list(bsdf.inputs["Base Color"].links) + list(bsdf.inputs["Normal"].links):
        nt.links.remove(link)
    bsdf.inputs["Roughness"].default_value = GOWN["roughness"]
    bsdf.inputs["Sheen Weight"].default_value = GOWN["sheen"]
    bsdf.inputs["Sheen Tint"].default_value = (1, 1, 1, 1)
    area, area_uv = 0.0, 0.0
    for obj in meshes:
        world, uv = obj.matrix_world, obj.data.uv_layers.active.data
        for poly in obj.data.polygons:
            p = [world @ obj.data.vertices[i].co for i in poly.vertices]
            q = [uv[i].uv for i in poly.loop_indices]
            for i in range(1, len(p) - 1):
                area += (p[i] - p[0]).cross(p[i + 1] - p[0]).length / 2
                area_uv += abs((q[i] - q[0]).cross(q[i + 1] - q[0])) / 2
    cells = math.sqrt(area / area_uv) / GOWN["spacing"]      # Punkte je UV-Einheit
    radius = GOWN["dot"] / GOWN["spacing"] / 2                # in Rasterzellen

    def vector(operation, a, b=None):
        node = nt.nodes.new("ShaderNodeVectorMath")
        node.operation = operation
        nt.links.new(a, node.inputs[0])
        if b is not None:
            node.inputs[1].default_value = b
        return node.outputs["Value" if operation == "LENGTH" else "Vector"]

    uv = nt.nodes.new("ShaderNodeTexCoord").outputs["UV"]
    # Abstand zur Mitte der Rasterzelle
    cell = vector("SUBTRACT", vector("FRACTION", vector("MULTIPLY", uv, (cells, cells, 0))), (0.5, 0.5, 0))
    dots = nt.nodes.new("ShaderNodeMapRange")        # 1 im Punkt, zum Rand weich auf 0 (gegen Flimmern)
    dots.inputs["From Min"].default_value, dots.inputs["From Max"].default_value = 0.7 * radius, radius
    dots.inputs["To Min"].default_value, dots.inputs["To Max"].default_value = 1.0, 0.0
    nt.links.new(vector("LENGTH", cell), dots.inputs["Value"])
    mix = nt.nodes.new("ShaderNodeMix")
    mix.data_type = "RGBA"
    mix.inputs["A"].default_value = (*GOWN["color"], 1.0)
    mix.inputs["B"].default_value = (*GOWN["dots"], 1.0)
    nt.links.new(dots.outputs["Result"], mix.inputs["Factor"])
    nt.links.new(mix.outputs["Result"], bsdf.inputs["Base Color"])
    mat.diffuse_color = (*GOWN["color"], 1.0)
    for obj in meshes:
        for slot in obj.material_slots:
            if slot.material == source:
                slot.material = mat
    return mat


def smoothstep(e0, e1, x):
    t = min(max((x - e0) / (e1 - e0), 0.0), 1.0)
    return t * t * (3 - 2 * t)


def bump(x, a, b, c, d):
    """0 unter a, steigt bis b auf 1, bleibt 1 bis c, faellt bis d auf 0."""
    return smoothstep(a, b, x) * (1 - smoothstep(c, d, x))


def fuller(meshes, armature, prefix):
    """Macht die Figur in der T-Pose (vor dem Rig) in der Mitte fuelliger: Bauch, Taille und unterer
    Ruecken werden von der senkrechten Achse durch die Huefte weg gestreckt. Der Abstand waechst um
    einen Anteil (FULLER), nicht um einen festen Betrag, so bleibt die Jacke ueber Hose und
    Reissverschluss in derselben Lage. Die Haut der Figur ist nur Kopf, Hals und Haende; Rumpf, Arme
    und Beine sind Jacke und Hose."""
    def head(name):
        return armature.matrix_world @ armature.data.bones[prefix + name].head_local
    f = FULLER
    hips, spine1, spine2 = (head(b).z for b in ("Hips", "Spine1", "Spine2"))
    center_y = head("Hips").y
    armpit = head("LeftArm").z - 0.08
    shoulder_x = head("LeftArm").x

    def offset(p):
        # vorne der Bauch, an den Seiten die Taille, hinten etwas Ruecken
        belly = bump(p.z, hips - 0.08, hips + 0.03, spine1, spine2 + 0.02)
        # die Arme in der T-Pose gehoeren nicht zum Rumpf
        torso = 1 - smoothstep(armpit - 0.05, armpit + 0.02, p.z) * smoothstep(0.8 * shoulder_x, 1.1 * shoulder_x, abs(p.x))
        dy = p.y - center_y
        return Vector((p.x * f["waist"], dy * (f["belly"] if dy < 0 else f["back"]), 0.0)) * belly * torso

    for obj in meshes:
        world, local = obj.matrix_world, obj.matrix_world.inverted()
        for v in obj.data.vertices:
            p = world @ v.co
            v.co = local @ (p + offset(p))
        obj.data.update()


def armpit_weights(meshes, armature, prefix):
    """Glaettet die Gewichte (alle Knochen) um jede Achsel (ARMPIT): jeder Punkt naehert sich iterations-mal
    um factor dem Mittel seiner Nachbarn, zum Rand der Kugel und zum Hals hin weich weniger. So dreht sich die
    Haut zwischen Rumpf und Oberarm auf breiter Flaeche mit, statt auf wenigen Zentimetern zu reissen."""
    def head(name):
        return armature.matrix_world @ armature.data.bones[prefix + name].head_local
    pits = [head(s + "Arm") - Vector((0, 0, ARMPIT["center"])) for s in ("Left", "Right")]
    neck = head("Neck")
    radius, (near, far), factor = ARMPIT["radius"], ARMPIT["neck"], ARMPIT["factor"]
    bones = {b.name for b in armature.data.bones}
    for obj in meshes:
        mesh = obj.data
        deform = {g.index for g in obj.vertex_groups if g.name in bones}
        mask = {}
        for v in mesh.vertices:
            p = obj.matrix_world @ v.co
            m = ((1 - smoothstep(0.5 * radius, radius, min((p - c).length for c in pits)))
                 * smoothstep(near, far, (p - neck).length))
            if m > 0:
                mask[v.index] = m
        neighbours = [[] for _ in mesh.vertices]
        for e in mesh.edges:
            a, b = e.vertices
            neighbours[a].append(b)
            neighbours[b].append(a)
        weights = {i: {g.group: g.weight for g in mesh.vertices[i].groups if g.group in deform}
                   for i in set(mask) | {n for i in mask for n in neighbours[i]}}
        for _ in range(ARMPIT["iterations"]):
            new = {}
            for i, m in mask.items():
                if not neighbours[i]:
                    continue
                mean = {}
                for n in neighbours[i]:
                    for g, w in weights[n].items():
                        mean[g] = mean.get(g, 0.0) + w / len(neighbours[i])
                own = weights[i]
                new[i] = {g: own.get(g, 0.0) + factor * m * (mean.get(g, 0.0) - own.get(g, 0.0))
                          for g in set(mean) | set(own)}
            weights.update(new)
        for i in mask:
            total = sum(weights[i].values()) or 1.0
            for g, w in weights[i].items():
                if w / total > 1e-4:
                    obj.vertex_groups[g].add([i], w / total, "REPLACE")
                else:
                    obj.vertex_groups[g].remove([i])


def mesh_object(scene, name, bm, mat, parent=None):
    mesh = bpy.data.meshes.new(PREFIX + name)
    bm.to_mesh(mesh)
    bm.free()
    mesh.materials.append(mat)
    obj = bpy.data.objects.new(PREFIX + name, mesh)
    scene.collection.objects.link(obj)
    obj.parent = parent
    return obj


def box(bm, size, center, bevel=0.0, segments=2):
    geom = bmesh.ops.create_cube(bm, size=1.0)
    verts = geom["verts"]
    bmesh.ops.scale(bm, vec=size, verts=verts)
    bmesh.ops.translate(bm, vec=center, verts=verts)
    if bevel:
        edges = list({e for v in verts for e in v.link_edges})
        bmesh.ops.bevel(bm, geom=edges, offset=bevel, segments=segments, affect="EDGES")


def bar(bm, x0, x1, radius, segments=32, y=0.0, z=0.0):
    """Zylinder entlang x von x0 bis x1, in Hoehe y/z."""
    geom = bmesh.ops.create_cone(bm, cap_ends=True, segments=segments, radius1=radius, radius2=radius,
                                 depth=x1 - x0)
    bmesh.ops.rotate(bm, verts=geom["verts"], cent=(0, 0, 0), matrix=Matrix.Rotation(math.pi / 2, 3, "Y"))
    bmesh.ops.translate(bm, verts=geom["verts"], vec=((x0 + x1) / 2, y, z))


def smooth(obj):
    obj.data.shade_smooth()
    return obj


class Builder:
    def __init__(self, scene):
        self.scene = scene
        self.materials = {key: material(key, color) for key, color in COLORS.items()}
        self.materials["metal"] = material("metal", COLORS["metal"], roughness=0.3)
        for key in ("rail", "white", "frame"):     # Kunststoff und Lack: etwas glaenzend
            self.materials[key] = material(key, COLORS[key], roughness=0.4)
        for key, (source, asset, res, size, detail, sheen) in TEXTURED.items():
            maps = (polyhaven_maps if source == "polyhaven" else ambientcg_maps)(asset, res)
            self.materials[key] = textured(key, COLORS[key], maps, size, detail, sheen=sheen)
        self.materials["floor"] = vinyl("floor", COLORS["floor"])
        # gebuerstetes Metall: Gitter, Infusionsstaender, Griffe
        metal = next(n for n in self.materials["metal"].node_tree.nodes if n.type == "BSDF_PRINCIPLED")
        metal.inputs["Metallic"].default_value, metal.inputs["Roughness"].default_value = 1.0, 0.3

    # --- Trainerin ---

    def character(self):
        """Importiert die Mixamo-Figur (mit ihren eigenen Materialien) und haengt das Skelett an die
        Gelenke."""
        if not os.path.exists(CHARACTER):
            raise SystemExit(f"Figur fehlt: {CHARACTER} (siehe Kopf dieser Datei)")
        before = set(bpy.data.objects)
        bpy.ops.import_scene.fbx(filepath=CHARACTER)
        new = set(bpy.data.objects) - before
        armature = next(o for o in new if o.type == "ARMATURE")
        self.armature = armature
        self.prefix = next(b.name for b in armature.data.bones if b.name.endswith("Hips"))[:-len("Hips")]
        for mat in {slot.material for obj in new for slot in obj.material_slots if slot.material}:
            matte(mat)
        for mat in {s.material for o in new if o.name.endswith("Body") for s in o.material_slots if s.material}:
            bsdf = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
            for name, value in SKIN.items():
                bsdf.inputs[name].default_value = value
        bpy.context.view_layer.update()
        fuller([o for o in new if o.type == "MESH"], armature, self.prefix)
        # Krankenhaushemd statt Jacke, ohne Reissverschluss
        meshes = {o.name.rsplit("_", 1)[-1]: o for o in new if o.type == "MESH"}
        gown(meshes["Shirt"].active_material, [meshes["Shirt"], meshes["Pants"]])
        meshes["Zipper"].hide_render = meshes["Zipper"].hide_viewport = True
        radius = SHOULDER_SMOOTH["armpit"]
        pits = [armature.matrix_world @ armature.data.bones[self.prefix + s + "Arm"].head_local
                - Vector((0, 0, ARMPIT["below"])) for s in ("Left", "Right")]
        for obj in new:
            obj.name = PREFIX + obj.name
            for mod in obj.modifiers:
                if mod.type == "ARMATURE":
                    # Dual-Quaternion-Skinning: Schultern und Ellbogen behalten ihr Volumen (SHOULDER_SMOOTH)
                    mod.use_deform_preserve_volume = True
            if obj.type == "MESH" and obj.name.endswith(("Body", "Shirt", "Pants")):
                # Die Haut glaetten, wo das Skelett sie staucht (Schultern, Achseln), und Kleidung mit ihr:
                # nur dort (SHOULDER_SMOOTH), sonst drueckt der Hals durch den Kragen
                group = obj.vertex_groups.new(name=PREFIX + "shoulder")
                names = {g.index: g.name for g in obj.vertex_groups}
                for v in obj.data.vertices:
                    weight = sum(g.weight for g in v.groups if names[g.group].endswith(SHOULDER_SMOOTH["bones"]))
                    p = obj.matrix_world @ v.co
                    pit = max(1 - smoothstep(0.5 * radius, radius, (p - c).length) for c in pits)
                    weight = max(min(1.0, weight), pit)
                    if weight:
                        group.add([v.index], weight, "REPLACE")
                corrective = obj.modifiers.new("CorrectiveSmooth", "CORRECTIVE_SMOOTH")
                corrective.rest_source, corrective.smooth_type = "ORCO", "LENGTH_WEIGHTED"
                corrective.iterations, corrective.factor = SHOULDER_SMOOTH["iterations"], SHOULDER_SMOOTH["factor"]
                corrective.use_pin_boundary, corrective.vertex_group = True, group.name
        armpit_weights([o for o in new if o.type == "MESH" and o.name.endswith("Shirt")], armature, self.prefix)
        self.rig()

        # Sitzend auf die Matratze, leicht eingesunken
        set_pose(self.scene, {})
        depsgraph = bpy.context.evaluated_depsgraph_get()
        lowest = min((obj.matrix_world @ v.co).z for obj in new if obj.type == "MESH"
                     for v in obj.evaluated_get(depsgraph).data.vertices)
        armature.location.z += BED["top"] - BED["sink"] - lowest
        bpy.context.view_layer.update()

    def bone(self, name):
        return self.armature.data.bones[self.prefix + name]

    def rig(self):
        """Gelenke als Empties (nur ihre Drehung zaehlt), darunter pro Knochen ein Ziel mit der
        Ruhelage des Knochens in Weltkoordinaten; der Knochen kopiert dessen Drehung."""
        root = self.joint("root", None)
        joints = {"root": root}
        for name, parent in JOINTS.items():
            joints[name] = self.joint(name, joints[parent])
            if name.split("_")[0] in TWIST_FIRST:
                joints[name].rotation_mode = "ZYX"
        armature = self.armature
        world = armature.matrix_world
        for joint, bones in BONES.items():
            for bone_name in bones:
                bone = self.bone(bone_name)
                rest = (world.to_3x3() @ bone.matrix_local.to_3x3()).normalized()
                correction = Matrix.Identity(3)
                if bone_name in HANGING:
                    direction = world @ bone.tail_local - world @ bone.head_local
                    correction = direction.rotation_difference(Vector((0, 0, -1))).to_matrix()
                target = bpy.data.objects.new(f"{PREFIX}target_{bone_name}", None)
                self.scene.collection.objects.link(target)
                target.parent = joints[joint]
                target.rotation_mode = "QUATERNION"
                target.rotation_quaternion = (correction @ rest).to_quaternion()
                target["demo_rest"] = list(target.rotation_quaternion)
                target.empty_display_size = 0.02
                constraint = armature.pose.bones[bone.name].constraints.new("COPY_ROTATION")
                constraint.target = target
                constraint.owner_space = constraint.target_space = "WORLD"

    def joint(self, name, parent):
        obj = bpy.data.objects.new(PREFIX + name, None)
        self.scene.collection.objects.link(obj)
        obj.parent = parent
        obj.rotation_mode = "XYZ"
        obj.empty_display_size = 0.02
        obj["demo_joint"] = name
        return obj

    def idle(self):
        """Liest aus dem Mixamo-Clip IDLE die kleinen Bewegungen von Ruecken, Kopf und Schultern: pro
        Knochen (IDLE_BONES) und Frame die Drehung gegenueber der mittleren Haltung des Clips, im Raum
        des Knochens. Die sitzende Haltung des Clips selbst faellt so heraus, uebrig bleiben Atmen und
        Bewegung. animate() legt sie ueber die Uebung (breathe())."""
        if not os.path.exists(IDLE):
            print(f"Clip fehlt: {IDLE} (siehe Kopf dieser Datei), die Demos bleiben ohne Atmen")
            return
        before = set(bpy.data.objects)
        bpy.ops.import_scene.fbx(filepath=IDLE)
        new = set(bpy.data.objects) - before
        clip = next(o for o in new if o.type == "ARMATURE")
        prefix = next(b.name for b in clip.data.bones if b.name.endswith("Hips"))[:-len("Hips")]
        start, end = (round(f) for f in clip.animation_data.action.frame_range)
        rotations = {name: [] for name in IDLE_BONES}
        for frame in range(start, end + 1):
            self.scene.frame_set(frame)
            for name in IDLE_BONES:
                rotations[name].append(clip.pose.bones[prefix + name].matrix_basis.to_quaternion())
        deltas = {}
        for name, quats in rotations.items():
            mean = Quaternion((0, 0, 0, 0))
            for q in quats:
                mean += q if q.dot(quats[0]) >= 0 else -q
            mean.normalize()
            deltas[name] = [list(mean.inverted() @ q) for q in quats]
        for obj in new:
            bpy.data.objects.remove(obj)
        self.scene.frame_set(1)
        self.scene["demo_idle"] = deltas

    # --- Hanteln und Stab ---

    def props(self):
        """Hanteln in beiden Faeusten, der Stab von Faust zu Faust."""
        set_pose(self.scene, {}, fist=True)
        for s in ("Left", "Right"):
            bm = bmesh.new()
            bar(bm, -0.065, 0.065, 0.011)
            dumbbell = mesh_object(self.scene, f"dumbbell_bar_{s}", bm, self.materials["metal"])
            bm = bmesh.new()
            for x in (-0.095, 0.065):
                bar(bm, x, x + 0.03, 0.034, segments=8)
            weights = mesh_object(self.scene, f"dumbbell_weights_{s}", bm, self.materials["plate"], dumbbell)
            for obj in (dumbbell, weights):
                obj["demo_prop"] = "dumbbells"
            center, across, forearm = grip(self.armature, self.prefix, s)
            z = across.cross(forearm).normalized()
            attach(dumbbell, self.armature, f"{self.prefix}{s}Hand",
                   Matrix.Translation(center) @ Matrix((across, z.cross(across), z)).transposed().to_4x4())
            # Mitte der Faust, fuer den Stab
            point = bpy.data.objects.new(f"{PREFIX}grip_{s}", None)
            self.scene.collection.objects.link(point)
            point.empty_display_size = 0.03
            attach(point, self.armature, f"{self.prefix}{s}Hand", Matrix.Translation(center))

        # Der Stab liegt mitten zwischen den Faeusten und zeigt von der linken zur rechten. An einer Hand
        # festgemacht wuerde er sich mit ihr neigen, sobald sich das Handgelenk dreht
        bm = bmesh.new()
        bar(bm, -0.55, 0.55, 0.014)
        stick = mesh_object(self.scene, "stick", bm, self.materials["wood"])
        stick["demo_prop"] = "stick"
        grips = {s: self.scene.objects[f"{PREFIX}grip_{s}"] for s in ("Left", "Right")}
        stick.constraints.new("COPY_LOCATION").target = grips["Left"]
        halfway = stick.constraints.new("COPY_LOCATION")
        halfway.target, halfway.influence = grips["Right"], 0.5
        track = stick.constraints.new("TRACK_TO")
        track.target, track.track_axis, track.up_axis = grips["Right"], "TRACK_NEGATIVE_X", "UP_Z"

    # --- Krankenbett ---

    def bed(self):
        """Krankenbett passend zur sitzenden Figur (Grundhaltung): die Rueckenlehne liegt an ihrem Ruecken,
        das Kissen fuellt den Spalt hinter dem Kopf, die Decke liegt ueber den Beinen (blanket()). Gibt
        das obere Ende der Lehne zurueck."""
        scene, m = self.scene, self.materials
        set_pose(scene, {})
        depsgraph = bpy.context.evaluated_depsgraph_get()
        meshes = {o.name.rsplit("_", 1)[-1]: o for o in scene.objects
                  if o.type == "MESH" and any(mod.type == "ARMATURE" for mod in o.modifiers)}

        def verts(name):
            obj = meshes[name].evaluated_get(depsgraph)
            return [obj.matrix_world @ v.co for v in obj.data.vertices]

        recline = math.radians(SEAT["recline"])
        up = Vector((0, math.sin(recline), math.cos(recline)))        # entlang der Lehne nach oben
        front = Vector((0, -math.cos(recline), math.sin(recline)))    # aus der Lehne heraus
        top, thick, width, back_len = BED["top"], BED["thick"], BED["width"], BED["back"]
        # die Lehne beruehrt den Ruecken (Jacke in der Mitte, ohne die Arme)
        back = min(front.dot(p) for p in verts("Shirt") if abs(p.x) < 0.12) - 0.005
        hinge_y = (top * front.z - back) / -front.y
        hinge = Vector((0, hinge_y, top))
        model = self.bed_model()
        if model:
            # die Lehne reicht bis ans Kopfende der Matratze des Modells
            back_len = model["head"] - hinge_y
        hinge_y -= 0.05    # flacher Teil bis unter die Lehne

        # Matratze: flacher Teil mit Laken (weiss), Lehne dunkelblau (Kontrast zu Ruecken und Armen)
        bm = bmesh.new()
        length = hinge_y - BED["foot"]
        box(bm, (width, length, thick), (0, BED["foot"] + length / 2, top - thick / 2), bevel=0.05, segments=5)
        mattress = smooth(mesh_object(scene, "mattress", bm, m["sheet"]))
        bm = bmesh.new()
        box(bm, (width, thick, back_len), (0, 0, 0), bevel=0.06, segments=5)
        backrest = smooth(mesh_object(scene, "backrest", bm, m["backrest"]))
        backrest.matrix_world = (Matrix.Translation(hinge + up * (back_len / 2) - front * (thick / 2))
                                 @ Matrix.Rotation(-recline, 4, "X"))
        head_end = hinge + up * back_len

        # Kissen hinter Kopf und Schultern: von der Lehne (in die es einsinkt) bis an den Hinterkopf
        neck = self.armature.matrix_world @ self.armature.pose.bones[self.prefix + "Neck"].head
        head = [p for p in verts("Body") if up.dot(p - neck) > 0 and abs(p.x) < 0.15]
        gap = max(min(front.dot(p) for p in head) - back, 0.03)
        bm = bmesh.new()
        box(bm, (0.62, gap + 0.08, 0.42), (0, 0, 0), bevel=0.05, segments=3)
        # in der Mitte bauchig, an den Ecken flach wie ein Kopfkissen
        for v in bm.verts:
            bulge = (1 - (2 * v.co.x / 0.62) ** 2) * (1 - (2 * v.co.z / 0.42) ** 2)
            v.co.y *= 0.55 + 0.45 * max(0.0, bulge)
        pillow = smooth(mesh_object(scene, "pillow", bm, m["pillow"]))
        pillow.matrix_world = (Matrix.Translation(neck + up * 0.1 + front * (back + (gap - 0.08) / 2 - front.dot(neck)))
                               @ Matrix.Rotation(-recline, 4, "X"))
        subsurf = pillow.modifiers.new("Subsurf", "SUBSURF")
        subsurf.levels = subsurf.render_levels = 3

        if model:
            self.back_of_bed = model["back"]
        else:
            self.frame(hinge_y, head_end)

        hips = self.armature.matrix_world @ self.armature.pose.bones[self.prefix + "Hips"].head
        blanket = self.blanket([meshes[n].evaluated_get(depsgraph) for n in ("Pants", "Sneakers")], hips.y - 0.26)
        # fit_camera() nimmt das Bett mit Decke ins Bild, das Gestell darunter darf angeschnitten sein
        for obj in (mattress, backrest, pillow, blanket):
            obj["demo_bed"] = True
        return head_end

    def bed_model(self):
        """Importiert das Bett BED_MODEL (glTF) ohne seine Matratze und sein Kissen, in Metern (BED_MODEL_SCALE),
        mit dem Kopfende nach +y, die Rollen auf dem Boden, das Fussende seiner Matratze bei BED["foot"], und
        gibt Kopfende der Matratze und Rueckseite des Kopfteils (y) zurueck. None ohne die Datei."""
        if not os.path.exists(BED_MODEL):
            print(f"Bett fehlt: {BED_MODEL} (siehe BED_MODEL), baue ein einfaches Gestell")
            return None
        before = set(bpy.data.objects)
        bpy.ops.import_scene.gltf(filepath=BED_MODEL)
        new = [o for o in bpy.data.objects if o not in before]
        bpy.context.view_layer.update()
        parts = {o.name.split(".")[0]: o for o in new if o.type == "MESH"}
        # alles in Weltkoordinaten festschreiben, dann drehen (Kopfende im Modell bei -y) und skalieren
        turn = Matrix.Rotation(math.pi, 4, "Z") @ Matrix.Scale(BED_MODEL_SCALE, 4)
        for obj in parts.values():
            obj.data.transform(turn @ obj.matrix_world)
            obj.parent = None
            obj.matrix_world = Matrix.Identity(4)
        for obj in new:
            if obj.type != "MESH":
                bpy.data.objects.remove(obj)
        mattress = parts.pop("Object_3")
        foot = min(v.co.y for v in mattress.data.vertices)
        head = max(v.co.y for v in mattress.data.vertices)
        bpy.data.objects.remove(mattress)
        # das Kissen ist das grosse zusammenhaengende Stueck in Object_9
        pillow_part = parts["Object_9"]
        bm = bmesh.new()
        bm.from_mesh(pillow_part.data)
        islands, seen = [], set()
        for v in bm.verts:
            if v in seen:
                continue
            island, stack = [], [v]
            seen.add(v)
            while stack:
                x = stack.pop()
                island.append(x)
                for e in x.link_edges:
                    w = e.other_vert(x)
                    if w not in seen:
                        seen.add(w)
                        stack.append(w)
            islands.append(island)
        bmesh.ops.delete(bm, geom=max(islands, key=len), context="VERTS")
        bm.to_mesh(pillow_part.data)
        bm.free()

        floor = min(v.co.z for obj in parts.values() for v in obj.data.vertices)
        shift = Vector((0, BED["foot"] - foot, -floor))
        for name, obj in parts.items():
            obj.data.transform(Matrix.Translation(shift))
            obj.name = PREFIX + "bed_" + name
            obj.data.materials.clear()
            obj.data.materials.append(self.materials[BED_MODEL_PARTS[name]])
            smooth(obj)
        back = max(v.co.y for obj in parts.values() for v in obj.data.vertices)
        return {"head": head + shift.y, "back": back}

    def frame(self, hinge_y, head_end):
        """Einfaches Gestell aus Formen, wenn das Modell (BED_MODEL) fehlt: Rahmen, Saeulen mit Rollen,
        Kopf- und Fussteil, Seitengitter an der Lehne."""
        scene, m = self.scene, self.materials
        top, thick, width = BED["top"], BED["thick"], BED["width"]
        bm = bmesh.new()
        frame_len = head_end.y + 0.1 - BED["foot"]
        box(bm, (width + 0.04, frame_len, 0.1), (0, BED["foot"] + frame_len / 2, top - thick - 0.05), bevel=0.01)
        for y in (BED["foot"] + 0.25, head_end.y - 0.15):
            box(bm, (0.5, 0.12, top - thick - 0.15), (0, y, (top - thick - 0.1) / 2 + 0.05), bevel=0.01)
            box(bm, (width - 0.1, 0.08, 0.05), (0, y, 0.1), bevel=0.01)
        bed_frame = mesh_object(scene, "bed_frame", bm, m["frame"])
        bm = bmesh.new()
        for x in (-(width / 2 - 0.08), width / 2 - 0.08):
            for y in (BED["foot"] + 0.25, head_end.y - 0.15):
                bmesh.ops.create_cone(bm, cap_ends=True, segments=16, radius1=0.05, radius2=0.05, depth=0.04,
                                      matrix=Matrix.Translation((x, y, 0.05)) @ Matrix.Rotation(math.pi / 2, 4, "Y"))
        wheels = mesh_object(scene, "bed_wheels", bm, m["plate"])
        bm = bmesh.new()
        box(bm, (width + 0.06, 0.05, 0.4), (0, BED["foot"] - 0.04, top - 0.12), bevel=0.022, segments=5)
        box(bm, (width + 0.06, 0.05, 1.0), (0, head_end.y + 0.12, top + 0.15), bevel=0.022, segments=5)
        boards = smooth(mesh_object(scene, "bed_boards", bm, m["board"]))
        # Griffleiste oben am Fussteil
        bm = bmesh.new()
        box(bm, (width - 0.1, 0.055, 0.05), (0, BED["foot"] - 0.04, top + 0.03), bevel=0.02, segments=4)
        smooth(mesh_object(scene, "bed_handle", bm, m["frame"]))
        bm = bmesh.new()
        rail_start, rail_end = hinge_y - 0.35, hinge_y + 0.3
        for x in (-(width / 2 + 0.03), width / 2 + 0.03):
            for z in (top + 0.08, top + 0.22):
                bmesh.ops.create_cone(bm, cap_ends=True, segments=12, radius1=0.015, radius2=0.015,
                                      depth=rail_end - rail_start,
                                      matrix=Matrix.Translation((x, (rail_start + rail_end) / 2, z))
                                      @ Matrix.Rotation(math.pi / 2, 4, "X"))
            for y in (rail_start + 0.03, rail_end - 0.03):
                box(bm, (0.025, 0.025, 0.26), (x, y, top + 0.05))
        rails = smooth(mesh_object(scene, "bed_rails", bm, m["metal"]))
        for obj in (bed_frame, wheels):
            smooth(obj)

        self.back_of_bed = head_end.y + 0.15

    def blanket(self, legs, end):
        """Decke ueber den Beinen vom Fussende bis end (y, Schoss): ein Gitter von oben auf Beine und
        Matratze gelegt; ueber die Luecke zwischen den Beinen gespannt (jeder Punkt mindestens so hoch
        wie der Mittelwert seiner Nachbarn); was ueber die Matratze hinausragt, haengt senkrecht herab."""
        width, top, foot = BED["width"], BED["top"], BED["foot"]
        hang = 0.28
        nx, ny = 60, 70
        xs = [-width / 2 - hang + (width + 2 * hang) * i / nx for i in range(nx + 1)]
        ys = [foot - hang + (end - foot + hang) * j / ny for j in range(ny + 1)]
        points, polygons = [], []
        for obj in legs:
            offset = len(points)
            points += [obj.matrix_world @ v.co for v in obj.data.vertices]
            polygons += [[offset + i for i in p.vertices] for p in obj.data.polygons]
        tree = BVHTree.FromPolygons(points, polygons)
        floor = {}
        for i, x in enumerate(xs):
            for j, y in enumerate(ys):
                cx, cy = max(-width / 2, min(width / 2, x)), max(foot, y)
                hit = tree.ray_cast(Vector((cx, cy, top + 1)), Vector((0, 0, -1)))[0]
                floor[i, j] = max(top + 0.008, hit.z + 0.012 if hit else 0)
        # Der Stoff liegt nicht in jeder Falte der Hose: erst jeden Punkt auf seine hoechsten Nachbarn heben
        floor = {(i, j): max(floor.get((i + a, j + b), 0) for a in (-2, -1, 0, 1, 2) for b in (-2, -1, 0, 1, 2))
                 for (i, j) in floor}
        neighbours = {(i, j): [(a, b) for a, b in ((i - 1, j), (i + 1, j), (i, j - 1), (i, j + 1)) if (a, b) in floor]
                      for (i, j) in floor}
        z = dict(floor)
        for _ in range(150):
            z = {k: max(floor[k], sum(z[n] for n in ns) / len(ns)) for k, ns in neighbours.items()}
        bm = bmesh.new()
        grid = {}
        for (i, j), h in z.items():
            x, y = xs[i], ys[j]
            # ueber die Kante: an die Kante gezogen und um den Ueberstand nach unten
            over_x, over_y = max(0.0, abs(x) - width / 2), max(0.0, foot - y)
            x = math.copysign(min(abs(x), width / 2 + 0.012 + 0.05 * over_x + 0.3 * over_y), x)
            y = max(y, foot - 0.012 - 0.05 * over_y - 0.3 * over_x)
            grid[i, j] = bm.verts.new((x, y, h - max(over_x, over_y)))
        for i in range(nx):
            for j in range(ny):
                bm.faces.new((grid[i, j], grid[i + 1, j], grid[i + 1, j + 1], grid[i, j + 1]))
        grid = {k: v.co.copy() for k, v in grid.items()}
        blanket = smooth(mesh_object(self.scene, "blanket", bm, self.materials["blanket"]))
        # weiche Falten
        wrinkles = bpy.data.textures.get(PREFIX + "wrinkles") or bpy.data.textures.new(PREFIX + "wrinkles", "CLOUDS")
        wrinkles.noise_scale, wrinkles.noise_depth = 0.12, 1
        displace = blanket.modifiers.new("Wrinkles", "DISPLACE")
        displace.texture, displace.texture_coords, displace.strength, displace.mid_level = wrinkles, "GLOBAL", 0.018, 0.5
        solidify = blanket.modifiers.new("Solidify", "SOLIDIFY")
        solidify.thickness, solidify.offset = 0.02, 1
        subsurf = blanket.modifiers.new("Subsurf", "SUBSURF")
        subsurf.levels = subsurf.render_levels = 1

        # Das weisse Laken ist oben ueber die Decke geschlagen: ein Streifen ueber den obersten Reihen
        bm = bmesh.new()
        rows = range(ny - 9, ny + 1)
        hem = {(i, j): bm.verts.new(grid[i, j] + Vector((0, 0, 0.022))) for i in range(nx + 1) for j in rows}
        for i in range(nx):
            for j in rows[:-1]:
                bm.faces.new((hem[i, j], hem[i + 1, j], hem[i + 1, j + 1], hem[i, j + 1]))
        sheet = smooth(mesh_object(self.scene, "sheet_fold", bm, self.materials["sheet"]))
        sheet.modifiers.new("Wrinkles", "DISPLACE").texture = wrinkles
        sheet.modifiers["Wrinkles"].texture_coords, sheet.modifiers["Wrinkles"].strength = "GLOBAL", 0.018
        solidify = sheet.modifiers.new("Solidify", "SOLIDIFY")
        solidify.thickness, solidify.offset = 0.012, 1
        sheet.modifiers.new("Subsurf", "SUBSURF").levels = 1
        sheet["demo_bed"] = True
        return blanket

    # --- Zimmer ---

    def room(self, head_end):
        """Krankenzimmer wie in den Testvideos: hinter dem Bett eine dunkelgruene Wandverkleidung bis
        ueber Kopfhoehe, darueber hellgraue Wand mit der Versorgungsleiste (Steckdosen, Gasanschluesse,
        gruene Schalter), das rote Spiralkabel der Klingel und weisse Kabel. Links ein Fenster."""
        scene, m = self.scene, self.materials
        wall_y = max(head_end.y + 0.2, self.back_of_bed + 0.06)
        bm = bmesh.new()
        box(bm, (8, 9, 0.02), (0, wall_y - 4.5, -0.01))
        mesh_object(scene, "floor", bm, m["floor"])
        bm = bmesh.new()
        box(bm, (8, 0.1, 3.0), (0, wall_y + 0.05, 1.5))
        box(bm, (0.1, 9, 3.0), (-2.4, wall_y - 4.5, 1.5))
        box(bm, (0.1, 9, 3.0), (2.4, wall_y - 4.5, 1.5))
        mesh_object(scene, "walls", bm, m["wall"])
        bm = bmesh.new()
        box(bm, (4.7, 0.03, 1.3), (0, wall_y - 0.015, 0.45 + 0.65))
        mesh_object(scene, "panel", bm, m["panel"])
        bm = bmesh.new()
        box(bm, (4.75, 0.02, 0.1), (0, wall_y - 0.01, 0.05))
        box(bm, (4.72, 0.045, 0.03), (0, wall_y - 0.025, 1.765), bevel=0.006)     # Abschlussleiste oben
        mesh_object(scene, "baseboard", bm, m["metal"])

        # Versorgungsleiste mit Steckdosen, Gasanschluessen und Schaltern
        rail_z = 1.95
        bm = bmesh.new()
        box(bm, (3.0, 0.12, 0.16), (0, wall_y - 0.06, rail_z), bevel=0.01)
        mesh_object(scene, "supply_rail", bm, m["rail"])
        bm, bm_sw = bmesh.new(), bmesh.new()
        for x in (-1.2, -1.1, -1.0, 0.85, 0.95, 1.05):
            box(bm, (0.07, 0.01, 0.07), (x, wall_y - 0.125, rail_z), bevel=0.005)
        for x in (-0.55, -0.4):
            bmesh.ops.create_cone(bm, cap_ends=True, segments=16, radius1=0.03, radius2=0.03, depth=0.04,
                                  matrix=Matrix.Translation((x, wall_y - 0.14, rail_z)) @ Matrix.Rotation(math.pi / 2, 4, "X"))
        for x in (0.25, 0.33, 0.41):
            box(bm_sw, (0.07, 0.01, 0.07), (x, wall_y - 0.125, rail_z), bevel=0.005)
        mesh_object(scene, "sockets", bm, m["socket"])
        mesh_object(scene, "switches", bm_sw, m["switch"])

        # Rotes Spiralkabel der Klingel von der Leiste zum Bett, weisse Kabel haengen herunter
        self.cable("cable_red", m["cable_red"], (-0.75, wall_y - 0.13, rail_z - 0.08),
                   (-BED["width"] / 2 - 0.03, head_end.y - 0.35, BED["top"] + 0.24), coil=True)
        self.cable("cable_white", m["white"], (0.95, wall_y - 0.13, rail_z - 0.08),
                   (0.75, wall_y - 0.08, 0.9))
        self.cable("cable_white2", m["white"], (1.05, wall_y - 0.13, rail_z - 0.08),
                   (1.1, wall_y - 0.06, 0.75))

        # Fenster in der linken Wand: Rahmen und Himmel
        bm = bmesh.new()
        y0, z0, w, h = wall_y - 1.6, 0.9, 1.3, 1.5
        for dy in (-w / 2, 0, w / 2):
            box(bm, (0.06, 0.06, h + 0.06), (-2.33, y0 + dy, z0 + h / 2))
        for dz in (0, h):
            box(bm, (0.06, w + 0.06, 0.06), (-2.33, y0, z0 + dz))
        mesh_object(scene, "window_frame", bm, m["white"])
        bm = bmesh.new()
        box(bm, (0.01, w, h), (-2.345, y0, z0 + h / 2))
        mesh_object(scene, "window_sky", bm, self.flat_material("sky_emit", COLORS["sky"]))

        # Nachttisch rechts neben dem Kopfende, mit Schublade und Griffen
        x, y = BED["width"] / 2 + 0.4, head_end.y - 0.15
        bm = bmesh.new()
        box(bm, (0.5, 0.45, 0.8), (x, y, 0.4), bevel=0.02, segments=3)
        smooth(mesh_object(scene, "bedside_table", bm, m["white"]))
        bm = bmesh.new()
        for z in (0.62, 0.3):
            box(bm, (0.42, 0.012, 0.004), (x, y - 0.226, z + 0.1))
            box(bm, (0.16, 0.025, 0.02), (x, y - 0.235, z), bevel=0.008)
        mesh_object(scene, "bedside_handles", bm, m["metal"])

        # Infusionsstaender links am Kopfende, mit Beutel
        x, y = -BED["width"] / 2 - 0.45, head_end.y + 0.05
        bm = bmesh.new()
        bmesh.ops.create_cone(bm, cap_ends=True, segments=16, radius1=0.012, radius2=0.012, depth=1.9,
                              matrix=Matrix.Translation((x, y, 0.95)))
        for k in range(5):      # fuenf Fuesse im Stern
            a = math.radians(72 * k)
            bmesh.ops.create_cone(bm, cap_ends=True, segments=8, radius1=0.012, radius2=0.012, depth=0.3,
                                  matrix=Matrix.Translation((x + 0.15 * math.cos(a), y + 0.15 * math.sin(a), 0.03))
                                  @ Matrix.Rotation(a, 4, "Z") @ Matrix.Rotation(math.pi / 2, 4, "Y"))
        box(bm, (0.36, 0.012, 0.012), (x, y, 1.88))
        smooth(mesh_object(scene, "iv_pole", bm, m["metal"]))
        bm = bmesh.new()
        box(bm, (0.12, 0.035, 0.2), (x + 0.12, y, 1.72), bevel=0.015, segments=3)
        smooth(mesh_object(scene, "iv_bag", bm, m["drip"]))

        # Vorhang an einer Deckenschiene rechts vom Bett, in weichen Falten
        bm = bmesh.new()
        x0, y0, y1, z0, z1 = BED["width"] / 2 + 1.0, wall_y - 0.1, wall_y - 1.7, 0.25, 2.55
        n, rows = 60, 12
        verts = [[bm.verts.new((x0 + 0.06 * math.sin(i / n * (y0 - y1) * 2 * math.pi / 0.22),
                                y0 + (y1 - y0) * i / n, z0 + (z1 - z0) * j / rows))
                  for j in range(rows + 1)] for i in range(n + 1)]
        for i in range(n):
            for j in range(rows):
                bm.faces.new((verts[i][j], verts[i + 1][j], verts[i + 1][j + 1], verts[i][j + 1]))
        curtain = smooth(mesh_object(scene, "curtain", bm, m["curtain"]))
        curtain.modifiers.new("Solidify", "SOLIDIFY").thickness = 0.01
        bm = bmesh.new()
        box(bm, (0.03, 3.0, 0.03), (x0, wall_y - 1.5, 2.6))
        mesh_object(scene, "curtain_track", bm, m["metal"])

    def cable(self, name, mat, start, end, coil=False):
        """Kabel als Kurve: durchhaengend von start nach end, oder (coil) als Spirale."""
        curve = bpy.data.curves.new(PREFIX + name, "CURVE")
        curve.dimensions = "3D"
        curve.bevel_depth = 0.006 if coil else 0.004
        curve.bevel_resolution = 2
        start, end = Vector(start), Vector(end)
        points = []
        n = 240 if coil else 24
        for i in range(n + 1):
            t = i / n
            p = start.lerp(end, t)
            p.z -= 0.25 * math.sin(math.pi * t) * (0.4 if coil else 1.0)
            if coil and 0.12 < t < 0.9:
                angle = t * 2 * math.pi * 55
                p += Vector((0.02 * math.cos(angle), 0.02 * math.sin(angle), 0))
            points.append(p)
        spline = curve.splines.new("POLY")
        spline.points.add(len(points) - 1)
        for point, p in zip(spline.points, points):
            point.co = (*p, 1)
        obj = bpy.data.objects.new(PREFIX + name, curve)
        obj.data.materials.append(mat)
        self.scene.collection.objects.link(obj)

    @staticmethod
    def flat_material(name, color):
        """Leuchtende Flaeche ohne Schattierung (Himmel im Fenster)."""
        mat = bpy.data.materials.new(PREFIX + name)
        nt = mat.node_tree
        nt.nodes.clear()
        emission = nt.nodes.new("ShaderNodeEmission")
        emission.inputs["Color"].default_value = (*color, 1.0)
        nt.links.new(emission.outputs[0], nt.nodes.new("ShaderNodeOutputMaterial").inputs["Surface"])
        return mat

    def lights(self):
        world = bpy.data.worlds.get(PREFIX + "world") or bpy.data.worlds.new(PREFIX + "world")
        world.use_nodes = True
        background = next(n for n in world.node_tree.nodes if n.type == "BACKGROUND")
        background.inputs["Color"].default_value = (0.8, 0.85, 0.9, 1.0)
        background.inputs["Strength"].default_value = 0.4
        # Rundumlicht aus einem echten Krankenzimmer (HDRI), sonst einfarbig
        path = polyhaven(HDRI[0], "hdri", "2k", "hdr")
        if path:
            environment = world.node_tree.nodes.new("ShaderNodeTexEnvironment")
            environment.image = bpy.data.images.load(path, check_existing=True)
            world.node_tree.links.new(environment.outputs["Color"], background.inputs["Color"])
            background.inputs["Strength"].default_value = HDRI[1]
        self.scene.world = world

        for name, (location, energy, size, color) in LIGHTS.items():
            light = bpy.data.lights.new(PREFIX + name, "AREA")
            light.shape = "RECTANGLE"
            light.energy, (light.size, light.size_y), light.color = energy, size, color
            obj = bpy.data.objects.new(PREFIX + name, light)
            obj.visible_camera = False       # das Fenster selbst ist nicht im Bild
            self.scene.collection.objects.link(obj)
            obj.location = location
            obj.rotation_euler = (Vector(LIGHT_TARGET) - Vector(location)).to_track_quat("-Z", "Y").to_euler()

    def camera(self):
        cam = bpy.data.cameras.new(PREFIX + "camera")
        cam.lens = 50
        cam.dof.use_dof, cam.dof.aperture_fstop = True, FSTOP      # Abstand setzt fit_camera()
        obj = bpy.data.objects.new(PREFIX + "camera", cam)
        self.scene.collection.objects.link(obj)
        self.scene.camera = obj


def grip(armature, prefix, s):
    """Mitte der Faust, Achse quer durch die Faust (senkrecht zum Unterarm), Richtung des Unterarms."""
    def point(bone, end="head"):
        pose_bone = armature.pose.bones[prefix + bone]
        return armature.matrix_world @ (pose_bone.head if end == "head" else pose_bone.tail)
    forearm = (point(f"{s}Hand") - point(f"{s}ForeArm")).normalized()
    across = point(f"{s}HandIndex1") - point(f"{s}HandPinky1")
    across = (across - across.dot(forearm) * forearm).normalized()
    center = (point(f"{s}HandMiddle1") + point(f"{s}HandMiddle3", "tail")) / 2
    return center, across, forearm


def attach(obj, armature, bone, world):
    """Haengt obj an einen Knochen, ohne dass es sich in der aktuellen Pose bewegt."""
    obj.parent, obj.parent_type, obj.parent_bone = armature, "BONE", bone
    bpy.context.view_layer.update()
    obj.matrix_world = world


def armature_of(scene):
    return next(o for o in scene.objects if o.type == "ARMATURE")


def set_pose(scene, pose, fist=False):
    """Stellt die Gelenke ohne Keyframes auf pose (ueber REST) und die Finger zur Faust oder locker."""
    pose = full_pose(pose)
    for name, obj in joints(scene).items():
        obj.rotation_euler = [math.radians(a) for a in pose.get(name, (0, 0, 0))]
    set_fingers(scene, fist)
    bpy.context.view_layer.update()


def set_fingers(scene, fist, opened=None, frame=None):
    """Faust (mit Hanteln oder Stab) oder locker gebeugt (FINGER_CURL), je Hand um opened ("Left"/
    "Right", 0..1) gestreckt; mit frame als Keyframe. Die Fingerknochen beugen um ihre lokale x-Achse."""
    for pose_bone in armature_of(scene).pose.bones:
        name = pose_bone.name.split(":")[-1]
        hand = "Left" if name.startswith("Left") else "Right"
        finger = name[len(hand):]
        if not finger.startswith("Hand") or not finger[4:-1] in FINGERS or finger.endswith("4"):
            continue
        segment = int(finger[-1]) - 1
        if fist:
            angle = (0, 35, 35)[segment] if finger[4:-1] == "Thumb" else 80
        else:
            angle = FINGER_CURL[finger[4:-1]][segment] * (1 - FINGER_OPEN * (opened or {}).get(hand, 0))
        pose_bone.rotation_mode = "XYZ"
        pose_bone.rotation_euler = (math.radians(angle), 0, 0)
        if frame is not None:
            pose_bone.keyframe_insert("rotation_euler", frame=frame)


def build_scene():
    """Baut die Szene SCENE neu auf (eine vorhandene wird ersetzt) und gibt sie zurueck. Im
    Hintergrund (-b) ohne Fenster wird die leere Startszene benutzt."""
    window = bpy.context.window
    if window:
        old = bpy.data.scenes.get(SCENE)
        if old:
            for obj in list(old.objects):
                bpy.data.objects.remove(obj)
            bpy.data.scenes.remove(old)
        scene = bpy.data.scenes.new(SCENE)
        window.scene = scene        # der FBX-Import legt seine Objekte in die aktive Szene
    else:
        scene = bpy.context.scene
        for obj in list(scene.objects):
            bpy.data.objects.remove(obj)
        scene.name = SCENE
    for mesh in [m for m in bpy.data.meshes if m.users == 0]:
        bpy.data.meshes.remove(mesh)

    builder = Builder(scene)
    builder.character()
    builder.props()
    builder.room(builder.bed())
    builder.lights()
    builder.camera()
    builder.idle()
    setup_render(scene)
    return scene


def gpu():
    """Schaltet alle GPUs fuer Cycles ein (OptiX, sonst CUDA) und gibt den Typ zurueck, ohne GPU None."""
    prefs = bpy.context.preferences.addons["cycles"].preferences
    for kind in ("OPTIX", "CUDA"):
        try:
            prefs.compute_device_type = kind
        except TypeError:
            continue
        prefs.get_devices()
        devices = [d for d in prefs.devices if d.type == kind]
        for d in prefs.devices:
            d.use = d.type == kind
        if devices:
            return kind
    prefs.compute_device_type = "NONE"
    return None


def vignette(scene):
    """Dunkelt die Ecken weich ab (GRADE["vignette"]): Bild mal weich gezeichnete Ellipse im Compositor."""
    tree = bpy.data.node_groups.new(PREFIX + "grade", "CompositorNodeTree")
    tree.interface.new_socket("Image", in_out="OUTPUT", socket_type="NodeSocketColor")
    nodes, links = tree.nodes, tree.links
    layers = nodes.new("CompositorNodeRLayers")
    layers.scene = scene
    mask = nodes.new("CompositorNodeEllipseMask")
    for name, value in (("Size", (0.85, 0.85)), ("Mask", 0.0), ("Value", 1.0)):
        if name in mask.inputs:
            mask.inputs[name].default_value = value
    blur = nodes.new("CompositorNodeBlur")
    links.new(mask.outputs[0], blur.inputs[0])
    width = scene.render.resolution_x * scene.render.resolution_percentage // 100
    for name, value in (("Size", (width // 5, width // 5)), ("Type", "Fast Gaussian")):
        if name in blur.inputs:
            try:
                blur.inputs[name].default_value = value
            except (TypeError, ValueError):
                pass
    # Rand: 1 - vignette, Mitte: 1
    edge = nodes.new("ShaderNodeMapRange")
    links.new(blur.outputs[0], edge.inputs["Value"])
    edge.inputs["To Min"].default_value = 1 - GRADE["vignette"]
    mix = nodes.new("ShaderNodeMix")
    mix.data_type, mix.blend_type = "RGBA", "MULTIPLY"
    mix.inputs["Factor"].default_value = 1.0
    # der Mix-Knoten hat A, B und Result je Datentyp: die Farb-Sockel nehmen
    a, b = [i for i in mix.inputs if i.type == "RGBA"]
    links.new(layers.outputs["Image"], a)
    links.new(edge.outputs["Result"], b)
    result = next(o for o in mix.outputs if o.type == "RGBA")
    links.new(result, nodes.new("NodeGroupOutput").inputs[0])
    scene.compositing_node_group = tree


def setup_render(scene):
    render = scene.render
    render.engine = "CYCLES"
    cycles = scene.cycles
    device = gpu()
    cycles.device = "GPU" if device else "CPU"
    print(f"Cycles auf {device or 'CPU'}", flush=True)
    cycles.samples = CYCLES["samples"]
    cycles.use_adaptive_sampling, cycles.adaptive_threshold = True, CYCLES["noise"]
    cycles.use_denoising = True
    # OpenImageDenoise, auf der GPU wenn vorhanden: der OptiX-Denoiser startet auf Colab nicht
    cycles.denoiser, cycles.denoising_use_gpu = "OPENIMAGEDENOISE", bool(device)
    cycles.denoising_input_passes = "RGB_ALBEDO_NORMAL"
    cycles.use_animated_seed = False        # gleiches Rauschmuster in jedem Frame: weniger Flimmern
    cycles.max_bounces = CYCLES["bounces"]
    cycles.caustics_reflective = cycles.caustics_refractive = False
    cycles.sample_clamp_indirect = CYCLES["clamp"]
    render.use_persistent_data = True       # Texturen und Szene bleiben zwischen den Frames geladen
    # keine Bewegungsunschaerfe: die Arme bleiben scharf, und jeder Frame rendert schneller
    render.use_motion_blur = False
    render.resolution_x, render.resolution_y = RESOLUTION
    render.resolution_percentage = 100
    render.fps, render.fps_base = FPS, 1.0
    view = scene.view_settings
    try:
        view.view_transform = "AgX"         # Glanzlichter auf Haut und Hemd ohne Ausbrennen
        looks = [i.identifier for i in view.bl_rna.properties["look"].enum_items]
        view.look = next((l for l in looks if l.endswith(GRADE["look"])), "None")
    except TypeError:
        pass
    view.exposure = GRADE["exposure"]
    vignette(scene)

    settings = render.image_settings
    if "media_type" in settings.bl_rna.properties:        # ab Blender 5: Bild oder Video
        settings.media_type = "VIDEO"
    settings.file_format = "FFMPEG"
    render.ffmpeg.format = "MPEG4"
    render.ffmpeg.codec = "H264"
    render.ffmpeg.constant_rate_factor = "HIGH"      # MEDIUM verwischt Gesicht und Kanten
    render.ffmpeg.ffmpeg_preset = "GOOD"
    render.ffmpeg.audio_codec = "NONE"


def joints(scene):
    return {obj["demo_joint"]: obj for obj in scene.objects if "demo_joint" in obj}


def fit_camera(scene, view):
    """Stellt die Kamera (Richtung aus VIEWS) so weit weg, dass die Figur (was ueber der Decke zu sehen
    ist: Oberkoerper, Kopf mit Haaren, Haende, Props) in jedem Frame der Uebung ganz im Bild ist, mit MARGIN Rand, und geht von dort, wo auch das ganze Bett
    mit Decke hineinpasst, ZOOM des Wegs zu der Stelle, wo nur noch die Figur passt. Fuer jeden Punkt
    sind die Kamerapositionen, die ihn zeigen, ein konvexer Bereich: auf der Strecke zwischen beiden
    bleibt die Figur also immer ganz im Bild."""
    azimuth, tilt = VIEWS[view]
    camera = scene.camera
    camera.rotation_euler = (math.radians(90 - tilt), 0, math.radians(azimuth))
    bpy.context.view_layer.update()
    axes = camera.matrix_world.to_3x3()
    # Pro Frame und Objekt nur die aeussersten Punkte in Bildrichtung (rechts, oben, diagonal)
    directions = [axes @ Vector(d) for d in ((1, 0, 0), (0, 1, 0), (1, 1, 0), (1, -1, 0))]
    objects = [o for o in scene.objects if o.type == "MESH" and not o.hide_render
               and (o.find_armature() or "demo_prop" in o or "demo_bed" in o)]
    points = {"figure": [], "bed": []}
    for frame in range(scene.frame_start, scene.frame_end + 1, 3):
        scene.frame_set(frame)
        depsgraph = bpy.context.evaluated_depsgraph_get()
        for obj in objects:
            if "demo_bed" in obj and frame != scene.frame_start:
                continue        # das Bett bewegt sich nicht
            evaluated = obj.evaluated_get(depsgraph)
            world = evaluated.matrix_world
            verts = [world @ v.co for v in evaluated.data.vertices]
            # Beine und Schuhe liegen unter der Decke: sie zaehlen zum Bett, nicht zur Figur
            part = points["bed" if "demo_bed" in obj or obj.name.endswith(UNDER_BLANKET) else "figure"]
            for d in directions:
                part.append(max(verts, key=d.dot))
                part.append(min(verts, key=d.dot))
    scene.frame_set(scene.frame_start)
    depsgraph = bpy.context.evaluated_depsgraph_get()

    def fit(pts):
        center = sum(pts, Vector()) / len(pts)
        grow = 1 / (1 - 2 * MARGIN)
        coords = [c for p in pts for c in center + (p - center) * grow]
        return camera.evaluated_get(depsgraph).camera_fit_coords(depsgraph, coords)[0]

    camera.location = fit(points["figure"] + points["bed"]).lerp(fit(points["figure"]), ZOOM)
    center(scene, camera, points["figure"])
    # scharf auf die Mitte der Figur, gemessen entlang der Blickrichtung
    bpy.context.view_layer.update()
    mid = sum(points["figure"], Vector()) / len(points["figure"])
    camera.data.dof.focus_distance = (mid - camera.location).dot(camera.matrix_world.to_3x3() @ Vector((0, 0, -1)))


def center(scene, camera, points):
    """Schiebt die Kamera quer zur Blickrichtung, bis die Figur (points) waagrecht in der Mitte des
    Bildes steht. Von schraeg (oblique) laege sie sonst am Rand, weil die Kamera nur einen Teil des Wegs
    vom Bett zur Figur geht. Bleibt dabei ein Punkt nicht im Bild (Rand MARGIN), bleibt die Kamera, wo
    sie war."""
    def span():
        bpy.context.view_layer.update()
        xs, ys = zip(*[world_to_camera_view(scene, camera, p)[:2] for p in points])
        return min(xs), max(xs), min(ys), max(ys)

    start = camera.location.copy()
    right = camera.matrix_world.to_3x3() @ Vector((1, 0, 0))
    depth = sum(((p - start).dot(camera.matrix_world.to_3x3() @ Vector((0, 0, -1))) for p in points)) / len(points)
    width = 2 * depth * math.tan(camera.data.angle_x / 2)    # Bildbreite in der mittleren Tiefe der Figur
    for _ in range(4):
        x0, x1, _, _ = span()
        camera.location += right * ((x0 + x1) / 2 - 0.5) * width
    x0, x1, y0, y1 = span()
    if min(x0, y0) < MARGIN / 2 or max(x1, y1) > 1 - MARGIN / 2:
        camera.location = start


def animate(scene, name):
    """Setzt die Keyframes der Uebung, blendet ihre Props ein und stellt die Kamera. Gibt die Zahl
    der Frames zurueck."""
    exercise = EXERCISES[name]
    rig = joints(scene)
    for obj in rig.values():
        obj.animation_data_clear()
    armature_of(scene).animation_data_clear()
    set_fingers(scene, exercise.get("fist", False))

    def key(pose, frame):
        for joint, rotation in full_pose(pose).items():
            rig[joint].rotation_euler = [math.radians(a) for a in rotation]
            rig[joint].keyframe_insert("rotation_euler", frame=frame)

    base = exercise.get("base", {})
    last = 1
    if "motion" in exercise and os.path.exists(os.path.join(APP_DIR, exercise["motion"]["rec"])):
        # Jeder Frame aus der Aufnahme: Arme entlang path, die Finger strecken sich
        motion = exercise["motion"]
        rec = recorded(motion["rec"], motion["signal"], motion.get("reps"))
        for k in range(len(rec["progress"]["L"])):
            pose = dict(base)
            for s in "LR":
                pose.update(along(motion["path"], rec["progress"][s][k], s, base))
            last = k + 1
            key(pose, last)
            if not exercise.get("fist"):
                set_fingers(scene, False, {hand: rec["progress"][s][k] for hand, s in (("Left", "L"), ("Right", "R"))},
                            frame=last)
    else:
        for t, pose in exercise["keys"]:
            last = 1 + round(t * TEMPO * FPS)
            key({**base, **pose}, last)

    breathe(scene, last)

    # Der letzte Keyframe gleicht dem ersten: ohne ihn wiederholt das Video nahtlos
    scene.frame_start, scene.frame_end = 1, last - 1
    scene.frame_set(1)

    props = exercise.get("props", [])
    for obj in scene.objects:
        if "demo_prop" in obj:
            obj.hide_render = obj.hide_viewport = obj["demo_prop"] not in props
    fit_camera(scene, exercise.get("view", "full"))
    return scene.frame_end


def breathe(scene, frames):
    """Legt die Bewegungen aus dem Clip (idle()) ueber die Uebung: jeder Knochen aus IDLE_BONES dreht
    sich zusaetzlich zu seinem Gelenk (das Ziel seiner Copy-Rotation dreht im Raum des Knochens mit).
    Am Anfang und Ende blendet IDLE_FADE sie aus, damit Frame 1 und frames gleich bleiben. Arme und
    Beine bleiben unberuehrt, die Winkel der Uebung bleiben also genau."""
    idle = scene.get("demo_idle")
    for name in IDLE_BONES:
        target = scene.objects[f"{PREFIX}target_{name}"]
        target.animation_data_clear()
        rest = Quaternion(target["demo_rest"])
        target.rotation_quaternion = rest
        if not idle:
            continue
        deltas = [Quaternion(q) if q[0] >= 0 else -Quaternion(q) for q in idle[name]]    # kurzer Weg
        for frame in range(1, frames + 1):
            t = (frame - 1) / FPS
            weight = smoothstep(0, IDLE_FADE, t) * smoothstep(0, IDLE_FADE, (frames - frame) / FPS)
            target.rotation_quaternion = rest @ Quaternion().slerp(deltas[(frame - 1) % len(deltas)], weight)
            target.keyframe_insert("rotation_quaternion", frame=frame)


def render(scene, name, version_dir, preview=False):
    """Rendert die Uebung nach demos/<name>.mp4 und kopiert sie nach version_dir; als Vorschau nur nach
    version_dir, die Demo der App bleibt dann unberuehrt."""
    os.makedirs(DEMO_DIR, exist_ok=True)
    frames = animate(scene, name)
    path = os.path.join(version_dir if preview else DEMO_DIR, f"{name}.mp4")
    scene.render.filepath = path
    bpy.ops.render.render(animation=True, scene=scene.name)
    if not preview:
        shutil.copy2(path, version_dir)
    print(f"{os.path.relpath(path, APP_DIR)}: {frames} Frames, {frames / FPS:.1f} s"
          + ("" if preview else f" (Kopie in {os.path.relpath(version_dir, APP_DIR)})"), flush=True)


def stills(scene, name, version_dir):
    """Rendert statt des Videos drei Bilder der Uebung (Anfang, nach 1/3 und 2/3) als PNG nach version_dir,
    zum Pruefen des Aussehens vor dem langen Lauf; die Zeit pro Bild steht im Log."""
    frames = animate(scene, name)
    settings = scene.render.image_settings
    if "media_type" in settings.bl_rna.properties:
        settings.media_type = "IMAGE"
    settings.file_format = "PNG"
    for frame in (scene.frame_start, scene.frame_start + frames // 3, scene.frame_start + 2 * frames // 3):
        scene.frame_set(frame)
        scene.render.filepath = os.path.join(version_dir, f"{name}_{frame:04d}.png")
        start = time.time()
        bpy.ops.render.render(write_still=True, scene=scene.name)
        print(f"{os.path.relpath(scene.render.filepath, APP_DIR)}: {time.time() - start:.1f} s", flush=True)


def preview_render(scene):
    """Schnelle Vorschau zum Pruefen der Bewegung (PREVIEW): kleiner, weniger Samples, ohne Raytracing und
    Bewegungsunschaerfe."""
    scene.render.engine = "BLENDER_EEVEE"
    scene.render.resolution_percentage = PREVIEW["percent"]
    scene.render.use_motion_blur = False
    scene.eevee.taa_render_samples = PREVIEW["samples"]
    scene.eevee.use_raytracing = False
    scene.compositing_node_group = None


def main():
    """Argumente nach "--": Uebungen (ohne: alle), optional --version NAME und --preview. Ohne Namen heisst
    die Version nach Datum und Uhrzeit des Laufs (z.B. 2026-10-02_1530). --preview rendert schnell und
    klein (preview_render()) und nur in den Versionsordner."""
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    preview, still = "--preview" in argv, "--stills" in argv
    argv = [a for a in argv if a not in ("--preview", "--stills")]
    version = datetime.datetime.now().strftime("%Y-%m-%d_%H%M")
    if "--version" in argv:
        i = argv.index("--version")
        version = argv[i + 1]
        del argv[i:i + 2]
    names = argv or list(EXERCISES)
    unknown = [n for n in names if n not in EXERCISES]
    if unknown:
        raise SystemExit(f"Unbekannte Uebung: {', '.join(unknown)} (bekannt: {', '.join(EXERCISES)})")
    version_dir = os.path.join(VERSIONS, version)
    os.makedirs(version_dir, exist_ok=True)
    shutil.copy2(os.path.abspath(__file__), version_dir)
    scene = build_scene()
    if preview:
        preview_render(scene)
    for name in names:
        if still:
            stills(scene, name, version_dir)
        else:
            render(scene, name, version_dir, preview)
    if not (preview or still):
        bpy.ops.wm.save_as_mainfile(filepath=os.path.join(DEMO_DIR, "demos.blend"), copy=True)


if __name__ == "__main__":
    main()
