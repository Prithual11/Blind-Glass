/*
 * Smart Blind Glasses - Parametric 3D Printable Frame (Single ESP32-CAM)
 *
 * Parts included:
 *  - Front frame with center OV2640 camera slot + ribbon channel
 *  - Left & Right hinged temple arms with M2 screw holes
 *  - Left & Right electronics pods (60 x 40 x 16 mm inner space per PDF spec)
 *  - Snap/screw-on pod lids & camera bridge lid
 *
 * Change `part` below to export individual STL files for printing:
 *   "assembled", "front", "left_arm", "right_arm", "pod_lid", "camera_lid"
 */

part = "assembled"; // [assembled, front, left_arm, right_arm, pod_lid, camera_lid]

$fn = 48;

// ---------------- Frame Dimensions (mm) ----------------
lens_diameter   = 50;
lens_rim        = 4;
bridge_width    = 20;
frame_thickness = 5;

// OV2640 Camera Module Slot (8.5 x 8.5 mm lens head)
cam_slot_w      = 9.2;
cam_slot_h      = 9.2;

// ---------------- Temple Arm & Pod Dimensions (mm) ----------------
arm_length      = 135;
arm_thickness   = 4;
arm_height      = 12;

// Pod inner cavity (matches 60 x 40 x 16 mm spec for ESP32-CAM / LiPo / BT module)
pod_inner_l     = 60;
pod_inner_h     = 40;
pod_inner_w     = 16;
wall            = 2.2;

m2_hole_d       = 2.2; // Clearance hole for M2 screw

// ---------------- Modules ----------------
module glasses_front() {
    total_x = lens_diameter + bridge_width;

    difference() {
        union() {
            // Left & Right lens rims
            for (sx = [-1, 1]) {
                translate([sx * (lens_diameter/2 + bridge_width/2), 0, 0])
                    cylinder(d = lens_diameter + 2*lens_rim, h = frame_thickness, center = true);
            }
            // Center bridge block (holds OV2640 camera lens)
            cube([bridge_width + 10, 14, frame_thickness], center = true);

            // Hinge tabs on outer edges
            for (sx = [-1, 1]) {
                translate([sx * (lens_diameter + bridge_width/2 + lens_rim - 1), 4, 0])
                    cube([8, 8, frame_thickness], center = true);
            }
        }

        // Lens cutouts
        for (sx = [-1, 1]) {
            translate([sx * (lens_diameter/2 + bridge_width/2), 0, 0])
                cylinder(d = lens_diameter, h = frame_thickness + 2, center = true);
        }

        // Center camera lens cutout
        cube([cam_slot_w, cam_slot_h, frame_thickness + 2], center = true);

        // M2 hinge screw holes
        for (sx = [-1, 1]) {
            translate([sx * (lens_diameter + bridge_width/2 + lens_rim + 1), 4, 0])
                cylinder(d = m2_hole_d, h = frame_thickness + 4, center = true);
        }
    }
}

module temple_arm(is_left = true) {
    side = is_left ? -1 : 1; // Outward offset for pod
    pod_outer_w = pod_inner_w + 2*wall;
    pod_outer_l = pod_inner_l + 2*wall;
    pod_outer_h = pod_inner_h + 2*wall;

    union() {
        // Hinge end with M2 hole
        difference() {
            translate([0, 4, 0])
                cube([arm_thickness, 12, arm_height], center = true);
            translate([0, 4, 0])
                cylinder(d = m2_hole_d, h = arm_height + 2, center = true);
        }

        // Main temple arm
        translate([0, arm_length/2, 0])
            cube([arm_thickness, arm_length, arm_height], center = true);

        // Electronics pod at rear/side of arm
        translate([side * (pod_outer_w/2 - arm_thickness/2), arm_length - pod_outer_l/2 - 5, 0]) {
            difference() {
                cube([pod_outer_w, pod_outer_l, pod_outer_h], center = true);
                // Hollow interior open on the outer face for the lid
                translate([side * wall, 0, 0])
                    cube([pod_inner_w + wall, pod_inner_l, pod_inner_h], center = true);
                // Wire pass-through slot toward front of arm
                translate([-side * (pod_outer_w/4), -pod_outer_l/2, 0])
                    cube([6, wall*3, 8], center = true);
            }
        }
    }
}

module pod_lid() {
    pod_outer_l = pod_inner_l + 2*wall;
    pod_outer_h = pod_inner_h + 2*wall;

    union() {
        // Outer plate
        cube([wall, pod_outer_l, pod_outer_h], center = true);
        // Inner friction-fit lip
        translate([-wall, 0, 0])
            difference() {
                cube([wall, pod_inner_l - 0.6, pod_inner_h - 0.6], center = true);
                cube([wall + 1, pod_inner_l - 4, pod_inner_h - 4], center = true);
            }
    }
}

module camera_lid() {
    difference() {
        cube([16, 16, 3], center = true);
        cylinder(d = 8.2, h = 5, center = true); // Lens aperture
    }
}

// ---------------- Render Selection ----------------
if (part == "assembled") {
    color("SlateGray") glasses_front();
    color("DimGray") translate([-(lens_diameter + bridge_width/2 + lens_rim + 1), 8, 0])
        temple_arm(true);
    color("DimGray") translate([(lens_diameter + bridge_width/2 + lens_rim + 1), 8, 0])
        temple_arm(false);
} else if (part == "front") {
    glasses_front();
} else if (part == "left_arm") {
    temple_arm(true);
} else if (part == "right_arm") {
    temple_arm(false);
} else if (part == "pod_lid") {
    pod_lid();
} else if (part == "camera_lid") {
    camera_lid();
}
