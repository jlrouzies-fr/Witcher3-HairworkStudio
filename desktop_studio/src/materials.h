// Desktop Groom Studio - strand material presets and the painted stiffness map. Our own code (MIT).
#pragma once
#include <string>
#include <vector>

#include "deskpack.h"
#include "groom.h"
#include "params.h"

// A material = every leaf value of physicalMaterials / graphicalMaterials (path -> value as stored in the redfur JSON).
struct MaterialPreset {
    std::string name, kind;   // kind: builtin | current | custom
    json values;              // {path: value}
    json configKeys;          // hairpipe config keys that produce it (look.mat_src, look.width, ...), may be empty
    std::string file;         // custom presets: their JSON file
};

bool isColourPath(const std::string& path);
json flattenMaterial(const json& physical, const json& graphical);
std::vector<MaterialPreset> loadPresets(const DeskPack& pk, const std::string& presetDir, const json& builtins);
// applies a preset as Look overrides; keepColours keeps the character's root / tip / spec colours and texture brightness
int applyPreset(Look& look, const MaterialPreset& p, bool keepColours);
bool saveCustomPreset(const Look& look, const std::string& name, const std::string& presetDir, std::string& err);

// Painted stiffness / root-stiffness map in growth-mesh UV space (the redfur's per-corner uvs).
// R = stiffness multiplier, G = root-stiffness multiplier (HairWorks multiplies the constant by the texel value).
struct StiffnessMap {
    int size = 512;
    std::vector<float> guideS, guideR;     // painted value per guide (index = groom guide index), default 1
    std::vector<unsigned char> rgba;       // rasterised texture
    int overlapTexels = 0;                 // texels written by faces that disagree (shared UVs in the card atlas)
    bool painted = false;
    void reset(size_t nGuides);
    void ensure(size_t nGuides);
    void rasterise(const Groom& g, const std::vector<std::array<float, 6>>* uvs = nullptr);
    bool uniform() const;
};

// Tied hair (2026-12-07, Studio issue 2): guides of a bun / braid / updo that must not be simulated. On export the growth
// faces whose three guides are all tied go to a second fur <comp>_tied with simulate = 0 (desk_export.split_tied, the
// pipeline's frozen_fur idea); the preview draws them from a second, not simulated HairWorks instance (App::hwTied).
// Hair fur only. Indices = groom guide indices (as the stiffness map); "look" = look values of the tied fur only
// (path -> value); "skin" = tied guides blended onto a bone by name (the bun's dangle bone; export only, the Studio
// skeleton has no dangle bones).
struct TiedSkin { std::string bone; float w = 0.4f; std::vector<char> mask; };
struct TiedState {
    std::vector<char> frozen;
    json look = json::object();
    std::vector<TiedSkin> skin;
    void reset(size_t n) { frozen.assign(n, 0); look = json::object(); skin.clear(); }
    // the export's rules that need no fur (desk_export.skin_tied, 2026-12-08): the bones of one guide share one weight
    // budget (sum of w <= 1) and a guide holds 4 bone weights. Empty = fine.
    std::string skinError() const {
        for (size_t i = 0; i < frozen.size(); i++) {
            float sum = 0; int nb = 0;
            for (auto& s : skin) if (i < s.mask.size() && s.mask[i]) { sum += s.w; nb++; }
            if (nb > 4) return "guide " + std::to_string(i) + " would be weighted to " + std::to_string(nb) + " bones: a guide holds 4 bone weights";
            if (sum > 1.0f + 1e-4f) return "guide " + std::to_string(i) + " would be weighted " + std::to_string(sum).substr(0, 5) + " in all (more than 1): bones on the same guides share one budget";
        }
        return {};
    }
    void ensure(size_t n) { if (frozen.size() < n) frozen.resize(n, 0); for (auto& s : skin) if (s.mask.size() < n) s.mask.resize(n, 0); }
    int count() const { int c = 0; for (char v : frozen) c += v ? 1 : 0; return c; }
    bool any() const { for (char v : frozen) if (v) return true; return false; }
    // faces of g by kind: all three guides tied / some but not all (those stay simulated)
    void faceCounts(const Groom& g, int& tiedFaces, int& mixedFaces) const {
        tiedFaces = mixedFaces = 0;
        for (auto& f : g.faces) {
            int k = 0;
            for (int c = 0; c < 3; c++) k += (f.g[c] >= 0 && f.g[c] < (int)frozen.size() && frozen[f.g[c]]) ? 1 : 0;
            if (k == 3) tiedFaces++; else if (k) mixedFaces++;
        }
    }
    // project / pack form: {"guides": n, "mask": [0 / 1 x n], "look": {...}, "skin": [{"bone", "w", "mask"}]}; null when nothing is tied
    json toJson(size_t n) const {
        if (!any()) return nullptr;
        json m = json::array();
        for (size_t i = 0; i < n; i++) m.push_back(i < frozen.size() && frozen[i] ? 1 : 0);
        json j = {{"guides", n}, {"mask", m}};
        if (!look.empty()) j["look"] = look;
        json sk = json::array();
        for (auto& s : skin) {
            json sm = json::array();
            bool on = false;
            for (size_t i = 0; i < n; i++) { bool v = i < s.mask.size() && s.mask[i] && i < frozen.size() && frozen[i]; sm.push_back(v ? 1 : 0); on = on || v; }
            if (on) sk.push_back({{"bone", s.bone}, {"w", s.w}, {"mask", sm}});
        }
        if (!sk.empty()) j["skin"] = sk;
        return j;
    }
    // false (state untouched) when the mask was made for another guide count
    bool fromJson(const json& j, size_t n) {
        if (!j.is_object() || !j.contains("mask") || !j["mask"].is_array() || j["mask"].size() != n) return false;
        reset(n);
        for (size_t i = 0; i < n; i++) frozen[i] = j["mask"][i].is_number() && j["mask"][i].get<double>() != 0 ? 1 : 0;
        if (j.contains("look") && j["look"].is_object()) look = j["look"];
        if (j.contains("skin") && j["skin"].is_array())
            for (auto& e : j["skin"]) {
                if (!e.is_object() || !e.contains("bone") || !e["bone"].is_string() || !e.contains("mask") || !e["mask"].is_array() || e["mask"].size() != n) continue;
                TiedSkin s;
                s.bone = e["bone"].get<std::string>();
                s.w = e.value("w", 0.4f);
                s.mask.assign(n, 0);
                for (size_t i = 0; i < n; i++) s.mask[i] = e["mask"][i].is_number() && e["mask"][i].get<double>() != 0 ? 1 : 0;
                skin.push_back(s);
            }
        return true;
    }
};

// Unique UV layout: the redfur's per-corner UVs come from the card atlas and many faces share texels, so a painted map
// cannot be told apart per region. When a stiffness map is painted, every growth face gets its own triangle in a grid
// atlas and the textures the fur samples through those UVs (density, colour) are re-baked into it, so preview and
// export stay identical to the original look while the stiffness map becomes per region.
struct UVAtlas {
    int size = 2048;
    std::vector<std::array<float, 6>> uv;      // per groom face (same order as Groom::faces)
    void build(const Groom& g);
    // bake a source image (RGBA, sampled through the ORIGINAL face uvs) into the atlas (RGBA); channel < 0 = all channels,
    // else that channel copied into R,G,B (density)
    void bake(const Groom& g, const unsigned char* src, int sw, int sh, int channel, std::vector<unsigned char>& out) const;
};
