-- The SPOT loader: the whole OSM data of one or more extracts into the table the SPOT query API
-- reads (README.md, "The contract"). osm2pgsql 2.x, flex output; run by load.sh.
--
-- Every tagged node, way and relation becomes one row of `planet`, with all of its tags (no key is
-- left out, no object is left out for its tags):
--   node                         -> POINT
--   way, closed and an area      -> POLYGON     (area rules below: the tags decide, as in iD/JOSM)
--   way, otherwise               -> LINESTRING
--   relation multipolygon,
--            boundary            -> POLYGON or MULTIPOLYGON (with holes)
--   relation route, waterway     -> LINESTRING or MULTILINESTRING (the member ways merged)
--   relation of any other type   -> GEOMETRYCOLLECTION of its node members (points) and way
--     (site, restriction,           members (lines); SPOT_LOADER_OTHER_RELATIONS=skip leaves them out
--     stop_area, street, ...)
-- A multipolygon or route whose own geometry cannot be built (rings that do not close, often at an
-- extract's edge) keeps its members as a GEOMETRYCOLLECTION too, so its tags stay searchable. An
-- object without any geometry (a relation of relations only, a way whose nodes are missing) has no
-- row in `planet`; it is listed in `spot_loader_notes` with the reason, as are the fallbacks.
--
-- Untagged objects have no row (they are the vertices and members of the others). The members of
-- every relation go to `planet_members` (relation, position, member type and id, role).

local OTHER_RELATIONS = os.getenv('SPOT_LOADER_OTHER_RELATIONS') or 'collection'

local planet = osm2pgsql.define_table({
    name = 'planet',
    -- osm_type 'N', 'W', 'R' and the OSM id; node_id is the column name the query API reads.
    ids = { type = 'any', id_column = 'node_id', type_column = 'osm_type', create_index = 'always' },
    columns = {
        { column = 'primitive_type', type = 'text', not_null = true },
        { column = 'tags', type = 'jsonb', not_null = true },
        { column = 'geom', type = 'geometry', projection = 4326, not_null = true },
    },
    indexes = {
        { column = 'geom', method = 'gist' },
        { column = 'tags', method = 'gin' },   -- jsonb_ops: `tags ? key` (the query API's ***any***)
    },
})

local members = osm2pgsql.define_table({
    name = 'planet_members',
    ids = { type = 'relation', id_column = 'relation_id' },
    columns = {
        { column = 'seq', type = 'int4', not_null = true },
        { column = 'member_type', type = 'text', not_null = true },   -- 'node', 'way', 'relation'
        { column = 'member_id', type = 'int8', not_null = true },
        { column = 'role', type = 'text' },
    },
    indexes = {
        { column = { 'member_type', 'member_id' }, method = 'btree' },
    },
})

local notes = osm2pgsql.define_table({
    name = 'spot_loader_notes',
    ids = { type = 'any', id_column = 'osm_id', type_column = 'osm_type' },
    columns = {
        { column = 'note', type = 'text', not_null = true },
        { column = 'tags', type = 'jsonb' },
    },
    indexes = {},
})

-- Closed ways that are areas (osm2pgsql/iD/JOSM area rules, abridged; the same as the GitHub
-- importer's filter.lua and the benchmark's earlier spot_full.lua, so a way is the same kind in all
-- three). true = any value is an area; a table = only these values.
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
            if not (k == 'highway' and v == 'pedestrian' and tags.area ~= 'yes') then
                return true
            end
        end
    end
    return false
end

local MEMBER_TYPES = { n = 'node', w = 'way', r = 'relation' }

local function note(object, text)
    notes:insert({ note = text, tags = object.tags })
end

local function insert(object, ptype, geom)
    if geom == nil or geom:is_null() then
        note(object, 'no geometry')
        return
    end
    planet:insert({ primitive_type = ptype, tags = object.tags, geom = geom })
end

function osm2pgsql.process_node(object)       -- called for tagged nodes only
    insert(object, 'node', object:as_point())
end

function osm2pgsql.process_way(object)        -- called for tagged ways only
    if object.is_closed and is_area(object.tags) then
        insert(object, 'way', object:as_polygon())
    else
        insert(object, 'way', object:as_linestring())
    end
end

function osm2pgsql.process_relation(object)   -- called for tagged relations only
    for i, m in ipairs(object.members) do
        members:insert({ seq = i, member_type = MEMBER_TYPES[m.type], member_id = m.ref, role = m.role })
    end
    local t = object.tags.type
    local geom
    if t == 'multipolygon' or t == 'boundary' then
        geom = object:as_multipolygon()
    elseif t == 'route' or t == 'waterway' then
        geom = object:as_multilinestring()
        if not geom:is_null() then geom = geom:line_merge() end
    elseif OTHER_RELATIONS == 'skip' then
        note(object, 'skipped: type=' .. tostring(t))
        return
    else
        insert(object, 'relation', object:as_geometrycollection())
        return
    end
    if geom:is_null() then
        -- its own geometry cannot be built: keep the members, so the tags stay searchable
        local collection = object:as_geometrycollection()
        if not collection:is_null() then
            note(object, 'type=' .. t .. ' not built: members kept as a collection')
        end
        insert(object, 'relation', collection)
        return
    end
    insert(object, 'relation', geom)
end
