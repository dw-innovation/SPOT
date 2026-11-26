-- Import for the e2e benchmark's osm_full database (all tags), run by e2e/stack.sh import with
-- SPOT_TAG_POLICY=all. Taken unchanged from the import proposal of the 2026 code review.
--
-- SPOT osm2pgsql flex config (proposal). Needs osm2pgsql >= 1.9 (tested 2.3.1).
--
-- One table `planet` in the shape the query API reads
-- (node_id, primitive_type, tags, geom), so no hand-made UNION view is needed.
--   nodes      -> Point
--   ways       -> Polygon when closed and area-like, else LineString
--   relations  -> MultiPolygon (type=multipolygon|boundary),
--                 MultiLineString (type=route|waterway), else skipped
--
-- Tag policy: TAG_POLICY = 'all' keeps every tag except editor/import
-- metadata; 'allowlist' keeps only the keys in KEEP_KEYS / KEEP_PREFIXES
-- (derive those from SPOT_OSM-tag-bundles.csv in CI, see check script).

local TAG_POLICY = os.getenv('SPOT_TAG_POLICY') or 'all'

-- Metadata never useful for SPOT searches.
local DROP_KEYS = {
    'created_by', 'source', 'note', 'fixme', 'FIXME', 'comment', 'odbl',
    'attribution', 'import_uuid', 'converted_by', 'geobase:*', 'KSJ2:*',
    'yh:*', 'osak:*', 'tiger:*', 'NHD:*', 'nhd:*', 'gnis:*', 'lacounty:*',
    'naptan:*', 'massgis:*', 'linz:*', 'osmarender:*', 'source:*', 'note:*',
    'fixme:*', 'mapillary', 'openGeoDB:*', 'project:*', 'ref:bag', 'bag:*',
}
local drop = osm2pgsql.make_clean_tags_func(DROP_KEYS)

-- Used only with TAG_POLICY = 'allowlist'. Generated list goes here.
local KEEP_KEYS = {}
if TAG_POLICY == 'allowlist' then
    for line in io.lines(os.getenv('SPOT_KEEP_KEYS') or '/data/keep_keys.txt') do
        local k = line:match('^%s*(.-)%s*$')
        if k ~= '' then KEEP_KEYS[k] = true end
    end
    KEEP_KEYS['type'] = true   -- needed to build relations
end
local KEEP_PREFIXES = {   -- whole families used by bundles / properties
    'name', 'addr:', 'building', 'roof:', 'diet:', 'cycleway', 'sidewalk',
    'busway', 'lanes', 'psv', 'bus', 'hov', 'seamark:', 'piste:',
    'generator:', 'healthcare', 'social_facility', 'climbing',
}

local function keep_key(k)
    if KEEP_KEYS[k] then return true end
    for _, p in ipairs(KEEP_PREFIXES) do
        if k:sub(1, #p) == p then return true end
    end
    return false
end

-- Returns true when the object has no tags left worth storing.
local function clean(tags)
    if drop(tags) then return true end
    if TAG_POLICY == 'allowlist' then
        for k in pairs(tags) do
            if not keep_key(k) then tags[k] = nil end
        end
    end
    local k = next(tags)
    -- nothing left, or only `type` (an untagged multipolygon's outline)
    return k == nil or (k == 'type' and next(tags, k) == nil)
end

local planet = osm2pgsql.define_table({
    name = 'planet',
    -- osm_type ('N','W','R') + node_id; node_id keeps the API's column name.
    ids = { type = 'any', id_column = 'node_id', type_column = 'osm_type' },
    columns = {
        { column = 'primitive_type', type = 'text', not_null = true },
        { column = 'tags', type = 'jsonb', not_null = true },
        { column = 'geom', type = 'geometry', projection = 4326, not_null = true },
    },
    indexes = {
        { column = 'geom', method = 'gist' },
        -- jsonb_ops supports `tags ? k` and `tags @> {k:v}`; the API should
        -- use `tags @> jsonb_build_object(k, v)` instead of `tags->>k = v`.
        { column = 'tags', method = 'gin' },
    },
})

-- Closed ways that are areas (osm2pgsql/iD/JOSM area rules, abridged).
-- true = any value is an area; table = only these values.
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
    highway = { pedestrian = true, rest_area = true, services = true,
                platform = true },
    waterway = { riverbank = true, dock = true, boatyard = true, dam = true },
    aerialway = { station = true },
}

local function is_area(tags)
    if tags.area == 'yes' then return true end
    if tags.area == 'no' then return false end
    for k, rule in pairs(AREA_KEYS) do
        local v = tags[k]
        if v and v ~= 'no' and (rule == true or rule[v]) then
            -- a closed highway=pedestrian is a square only with area=yes
            if k == 'highway' and v == 'pedestrian' and tags.area ~= 'yes' then
                -- fall through to other keys
            else
                return true
            end
        end
    end
    return false
end

local function insert(object, ptype, geom)
    if geom:is_null() then return end
    planet:insert({ primitive_type = ptype, tags = object.tags, geom = geom })
end

function osm2pgsql.process_node(object)
    if clean(object.tags) then return end
    insert(object, 'node', object:as_point())
end

function osm2pgsql.process_way(object)
    if clean(object.tags) then return end
    if object.is_closed and is_area(object.tags) then
        insert(object, 'way', object:as_polygon())
    else
        insert(object, 'way', object:as_linestring())
    end
end

function osm2pgsql.process_relation(object)
    local t = object.tags.type
    if clean(object.tags) then return end
    if t == 'multipolygon' or t == 'boundary' then
        insert(object, 'relation', object:as_multipolygon())
    elseif t == 'route' or t == 'waterway' then
        insert(object, 'relation', object:as_multilinestring():line_merge())
    end
    -- other relation types (site, restriction, stop_area, ...) have no
    -- geometry of their own; add object:as_geometrycollection() if wanted.
end
