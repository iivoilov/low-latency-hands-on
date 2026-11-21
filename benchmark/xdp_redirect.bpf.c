// Redirect only the lab IPv4 multicast/UDP stream; pass all other traffic.
#include <linux/bpf.h>
#include <bpf/bpf_helpers.h>

struct {
    __uint(type, BPF_MAP_TYPE_XSKMAP);
    __uint(max_entries, 64);
    __type(key, __u32);
    __type(value, __u32);
} xsks SEC(".maps");

extern int bpf_xdp_metadata_rx_timestamp(const struct xdp_md *ctx, __u64 *timestamp) __ksym;

struct rx_metadata {
    __u64 timestamp;
    __s32 status;
    __u32 magic;
#ifdef LAB_XDP_TIMING
    __u64 xdp_monotonic_ns;
    __u32 queue;
    __u32 cpu;
#endif
};

SEC("xdp")
int lab_redirect(struct xdp_md *ctx) {
    unsigned char *data = (void *)(long)ctx->data;
    unsigned char *end = (void *)(long)ctx->data_end;
    if (data + 34 > end || data[12] != 8 || data[13] != 0 ||
        data[14] != 0x45 || data[23] != 17 ||
        data[30] != 239 || data[31] != 255 || data[32] != 0 || data[33] != 1)
        return XDP_PASS;
    if (data + 42 > end || data[36] != (30001 >> 8) || data[37] != (30001 & 255))
        return XDP_PASS;
    __u64 timestamp = 0;
    int status = bpf_xdp_metadata_rx_timestamp(ctx, &timestamp);
#ifdef LAB_XDP_TIMING
    __u64 xdp_monotonic_ns = bpf_ktime_get_ns();
#endif
    if (bpf_xdp_adjust_meta(ctx, -(int)sizeof(struct rx_metadata)))
        return XDP_PASS;
    struct rx_metadata *metadata = (void *)(long)ctx->data_meta;
    data = (void *)(long)ctx->data;
    if ((void *)(metadata + 1) > (void *)data)
        return XDP_PASS;
    metadata->timestamp = timestamp;
    metadata->status = status;
    metadata->magic = 0x58534b31;
#ifdef LAB_XDP_TIMING
    metadata->magic = 0x58534b32;
    metadata->xdp_monotonic_ns = xdp_monotonic_ns;
    metadata->queue = ctx->rx_queue_index;
    metadata->cpu = bpf_get_smp_processor_id();
#endif
    return bpf_redirect_map(&xsks, ctx->rx_queue_index, XDP_PASS);
}

char license_text[] SEC("license") = "GPL";
