-- SPOT import (osm2pgsql flex output). Needs osm2pgsql >= 1.7 (geometry objects); runs on 2.x.

-- define empty tables
local tables = {}

-- define nodes table
tables.nodes = osm2pgsql.define_node_table('nodes', {{
    column = 'tags',
    type = 'jsonb'
}, {
    column = 'geom',
    type = 'point',
    projection = 4326
}})

-- define ways table
tables.ways = osm2pgsql.define_way_table('ways', {{
    column = 'tags',
    type = 'jsonb'
}, {
    column = 'geom',
    type = 'geometry',
    projection = 4326
}})

-- define relations table
tables.relations = osm2pgsql.define_relation_table('relations', {{
    column = 'tags',
    type = 'jsonb'
}, {
    column = 'geom',
    type = 'geometry',
    projection = 4326
}})

tables.boundaries = osm2pgsql.define_area_table('boundaries', {{
    column = 'tags',
    type = 'jsonb'
}, {
    column = 'geom',
    type = 'geometry',
    projection = 4326
}})

-- define function to load allowed tags from a file (one key per line; blanks and # comments skipped)
local function load_allowed_tags(filename)
    local allowed_tags = {}
    for line in io.lines(filename) do
        local key = line:match('^%s*(.-)%s*$')
        if key ~= '' and key:sub(1, 1) ~= '#' then
            allowed_tags[key] = true
        end
    end
    return allowed_tags
end

-- define allowed tags (SPOT_ALLOWED_TAGS overrides the path)
local allowed_tags = load_allowed_tags(os.getenv('SPOT_ALLOWED_TAGS') or '/data/allowed_tags.txt')

-- define function to filter tags
local function filter_tags(tags)
    local filtered = {}
    local has_allowed_tag = false
    for k, v in pairs(tags) do
        if allowed_tags[k] then
            filtered[k] = v
            has_allowed_tag = true
        end
    end
    return filtered, has_allowed_tag
end

-- insert a row unless its geometry could not be built (add_row was removed in osm2pgsql 2.0)
local function insert(tbl, tags, geom)
    if not geom:is_null() then
        tbl:insert{
            tags = tags,
            geom = geom
        }
    end
end

-- process function for nodes
function osm2pgsql.process_node(object)
    local filtered_tags, has_allowed_tag = filter_tags(object.tags)
    if has_allowed_tag then
        insert(tables.nodes, filtered_tags, object:as_point())
    end
end

-- Closed ways that are areas (osm2pgsql/iD/JOSM area rules, abridged; the same rules as the
-- all-tags import of the end-to-end benchmark). true = any value is an area; a table = only
-- these values. Decided on all tags of the way, before the allow list.
local AREA_KEYS = {
    aeroway = true, amenity = true, boundary = true, building = true,
    ['building:part'] = true, craft = true, healthcare = true,
    historic = true, landuse = true, landcover = true, leisure = true,
    military = true, office = true, place = true, shop = true,
    tourism = true, club = true, golf = true, playground = true,
    ['area:highway'] = true, attraction = true, emergency = true,
    natural = { wood = true, scrub = true, water = true, wetland = true,
                beach = true, sand = true, grassland = true, heath = true,
                glacier = true, bare_rock = true, scree = true, bay = true,
                mud = true, shingle = true, fell = true },
    man_made = { pier = true, works = true, wastewater_plant = true,
                 water_works = true, bridge = true, tower = true,
                 silo = true, storage_tank = true, reservoir_covered = true,
                 bunker_silo = true, gasometer = true },
    power = { plant = true, substation = true, generator = true,
              transformer = true },
    railway = { station = true, platform = true, turntable = true },
    public_transport = { platform = true, station = true },
    -- a closed highway=pedestrian is a square only with area=yes
    highway = { rest_area = true, services = true, platform = true },
    waterway = { riverbank = true, dock = true, boatyard = true, dam = true },
    aerialway = { station = true },
}

local function is_area(tags)
    if tags.area == 'yes' then return true end
    if tags.area == 'no' then return false end
    for k, rule in pairs(AREA_KEYS) do
        local v = tags[k]
        -- A value of 'no' switches the key off (building=no is not a building).
        if v and v ~= 'no' and (rule == true or rule[v]) then
            return true
        end
    end
    return false
end

-- process function for ways: a closed way with area tags is an area, every other way a line
-- (fences, roundabouts, closed paths)
function osm2pgsql.process_way(object)
    local filtered_tags, has_allowed_tag = filter_tags(object.tags)
    if not has_allowed_tag then
        return
    end
    if object.is_closed and is_area(object.tags) then
        insert(tables.ways, filtered_tags, object:as_polygon())
    else
        insert(tables.ways, filtered_tags, object:as_linestring())
    end
end

-- process function for relations (one function: a second definition replaces the first)
--   type=multipolygon|boundary -> (multi)polygon, with its holes
--   type=route|waterway        -> multiline
--   other types (site, restriction, ...) have no geometry of their own and are skipped
-- Administrative boundaries also go to `boundaries`, with all their tags.
function osm2pgsql.process_relation(object)
    local relation_type = object.tags.type
    local filtered_tags, has_allowed_tag = filter_tags(object.tags)
    if relation_type == 'multipolygon' or relation_type == 'boundary' then
        local geom = object:as_multipolygon()
        if has_allowed_tag then
            insert(tables.relations, filtered_tags, geom)
        end
        if object.tags.boundary == 'administrative' then
            insert(tables.boundaries, object.tags, geom)
        end
    elseif relation_type == 'route' or relation_type == 'waterway' then
        if has_allowed_tag then
            insert(tables.relations, filtered_tags, object:as_multilinestring():line_merge())
        end
    end
end
